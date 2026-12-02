"""SSH discovery, installation and reversible disable, confined to /data/xiaoai-plus."""
import argparse
import concurrent.futures
import configparser
from datetime import datetime
import io
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tarfile
import time
if sys.flags.isolated:
    # The Windows embedded runtime omits the source script's own directory.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from firmware import LOCAL, ROOT, download, sha, StatusParser

PACKAGE_SHA = '34629b02148219eed88eb1662b50c13ff7c221b176a3fb0231eec38c770704d5'
PACKAGE_SIZE = 10287484
PACKAGE_URL = 'https://github.com/rolazd/xiaoai-doubao/releases/download/v0.1.0/xiaoai-doubao-oh2p-v0.1.0.tar.gz'
MODEL_URL = 'https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20.tar.bz2'
MODEL_SHA = '68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6'
CA_URL = 'https://curl.se/ca/cacert-2026-11-05.pem'
CA_SHA = '427c064216761a1e72a8b30f0d954d08cb6e4435a82091fb865afd20c8497285'
APP='/data/xiaoai-plus'
BRIDGE_CA_PATH = APP + '/assets/openai-bridge-ca.crt'
FAMILY_KEYWORDS = 'keywords_nihao_liao.txt'
FAMILY_KEYWORDS_PATH = APP + '/keywords/' + FAMILY_KEYWORDS

# Match the managed executable and the guardian's script argument. A stale PID
# file may refer to an unrelated process after reboot.
STOP_MANAGED_APP = r'''
stop_one() {
  kill "$1" 2>/dev/null || return 0
  remaining=8
  while kill -0 "$1" 2>/dev/null; do
    case "$(cat "/proc/$1/stat" 2>/dev/null || true)" in *') Z '*) break ;; esac
    [ "$remaining" -gt 0 ] || return 1
    sleep 1
    remaining=$((remaining - 1))
  done
}
if [ -f guardian.pid ] && [ ! -L guardian.pid ]; then
  pid=$(cat guardian.pid)
  case "$pid" in ''|*[!0-9]*) exit 1 ;; esac
  [ "$pid" -gt 1 ] || exit 1
  if [ -r "/proc/$pid/cmdline" ]; then
    if tr '\0' '\n' < "/proc/$pid/cmdline" | grep -Fxq "$PWD/boot.sh" ||
       { [ "$(readlink "/proc/$pid/cwd")" = "$PWD" ] &&
         tr '\0' '\n' < "/proc/$pid/cmdline" | grep -Fxq './boot.sh'; }; then
      stop_one "$pid"
    fi
  fi
fi
for pid in $(pidof xiaoai_plus_speaker || true); do
  case "$pid" in ''|*[!0-9]*) exit 1 ;; esac
  if [ "$pid" -gt 1 ] && [ "$(readlink "/proc/$pid/exe")" = "$PWD/xiaoai_plus_speaker" ]; then
    stop_one "$pid"
  fi
done
'''

def run(cmd, data=None, timeout=30):
    p=subprocess.run(list(map(str,cmd)),input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
    if p.returncode: raise RuntimeError('command failed: '+str(cmd[0])+' (details suppressed to protect credentials)')
    return p.stdout.decode(errors='replace')

def ssh(a,cmd,data=None,timeout=30):
    return run(['ssh','-p',str(a.port),'-i',str(a.key.expanduser()),'-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=yes','-o','UserKnownHostsFile='+str(a.known_hosts),'-o','HostKeyAlgorithms=+ssh-rsa','-o','PubkeyAcceptedAlgorithms=+ssh-rsa','root@'+a.host,cmd],data,timeout)

def discovery(a):
    if not a.host:
        if not a.mac or not re.fullmatch(r'(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}',a.mac): raise RuntimeError('请从米家App抄写MAC参数')
        route=run(['route','-n','get','default']);iface=re.search(r'interface:\s*(\S+)',route).group(1)
        ip=run(['ipconfig','getifaddr',iface]).strip();mask=run(['ipconfig','getoption',iface,'subnet_mask']).strip()
        network=ipaddress.ip_network(ip+'/'+mask,strict=False)
        def probe(host):
            try:
                with socket.create_connection((str(host),22),timeout=.25): pass
            except OSError: pass
        with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:list(pool.map(probe,network.hosts()))
        arp=run(['arp','-an']);wanted=a.mac.lower().replace('-',':')
        matches=[]
        for line in arp.splitlines():
            m=re.search(r'\(([^)]+)\) at ([0-9a-f:]+)',line)
            if m and ':'.join(x.zfill(2) for x in m[2].split(':'))==wanted:matches.append(m[1])
        if len(matches)!=1: raise RuntimeError('MAC没有唯一IP；确认同Wi-Fi、非蓝牙模式')
        a.host=matches[0]
    scan=run(['ssh-keyscan','-t','rsa','-p',str(a.port),a.host]).encode()
    if not scan.strip(): raise RuntimeError('SSH host key missing')
    host=a.host if a.port==22 else '['+a.host+']:'+str(a.port)
    if a.known_hosts.exists():
        old=run(['ssh-keygen','-F',host,'-f',a.known_hosts])
        oldkeys={tuple(x.split()[1:3]) for x in old.splitlines() if x and not x.startswith('#')}
        newkeys={tuple(x.split()[1:3]) for x in scan.decode().splitlines() if x and not x.startswith('#')}
        if not oldkeys or not oldkeys.intersection(newkeys) or any(ot==nt and ok!=nk for ot,ok in oldkeys for nt,nk in newkeys): raise RuntimeError('主机指纹与记录不符')
    else:
        a.known_hosts.write_bytes(scan);a.known_hosts.chmod(0o600)
    print(run(['ssh-keygen','-lf',a.known_hosts]).strip())
    print(precheck(a,0))
    p=LOCAL/'speaker.json';p.write_text(json.dumps({'host':a.host,'port':a.port}));p.chmod(0o600)

def precheck(a, size):
    text=ssh(a,"cat /usr/share/mico/version; cat /proc/mtd; df -Pk /data; if [ -d /data/xiaoai-plus ]; then echo EXISTING_INSTALL; else echo NEW_INSTALL; fi")
    if not re.search(r'\bOH2P\b',text) or not re.search(r'\b1\.62\.2\b',text): raise RuntimeError('仅支持OH2P 1.62.2')
    df=ssh(a,"df -Pk /data | tail -1").split()
    if int(df[3])*1024<=size*2: raise RuntimeError('/data剩余空间必须大于安装包两倍')
    return text

def check_private_ini(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > 65536:
        raise RuntimeError('音箱INI须为普通文件，最多64 KiB')
    if os.name != 'nt':
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise RuntimeError('音箱INI须为0600')
        return
    if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise RuntimeError('音箱INI不能是重解析点')
    # prepare.py creates a protected pairing directory with inheritable ACEs
    # for this user and SYSTEM. Check the effective file ACL before reading its token.
    script = r'''
$ErrorActionPreference = 'Stop'
$path = $env:XIAOAI_PRIVATE_INI
$sid = [System.Security.Principal.SecurityIdentifier]
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$acl = Get-Acl -LiteralPath $path
$folder = Get-Acl -LiteralPath ([IO.Path]::GetDirectoryName($path))
if (-not $folder.AreAccessRulesProtected) { exit 1 }
foreach ($item in @($folder, $acl)) {
  $allows = @($item.GetAccessRules($true, $true, $sid) |
      Where-Object { $_.AccessControlType -eq 'Allow' } |
      ForEach-Object { $_.IdentityReference.Value } | Sort-Object -Unique)
  if ($user -notin $allows -or @($allows | Where-Object { $_ -notin @($user, 'S-1-5-18') }).Count) { exit 1 }
  if ($item.GetOwner($sid).Value -notin @($user, 'S-1-5-18', 'S-1-5-32-544')) { exit 1 }
}
'''
    powershell = Path(os.environ['SystemRoot']) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-Command', script],
                            env={**os.environ, 'XIAOAI_PRIVATE_INI': str(path.absolute())},
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=25)
    if result.returncode:
        raise RuntimeError('请使用prepare.py的私有配对目录，确认该目录和INI只允许当前用户和SYSTEM访问')

def bridge_payload(a):
    """Validate an application-only update locally before contacting the speaker."""
    if not (a.openai_bridge_config and a.bridge_ca and a.package and a.package_sha):
        raise RuntimeError('OpenAI模式需要 --openai-bridge-config、--bridge-ca、--package 和 --package-sha')
    if a.memory_server or a.device_secret_file or a.child:
        raise RuntimeError('OpenAI模式从完整INI读取设置，请勿另传记忆或孩子参数')
    if not re.fullmatch('[0-9a-fA-F]{64}', a.package_sha) or sha(a.package) != a.package_sha.lower():
        raise RuntimeError('自编译安装包的SHA-256不匹配')
    check_private_ini(a.openai_bridge_config)
    ini = a.openai_bridge_config.read_bytes()
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read_string(ini.decode('utf-8'))
    if (cfg.get('realtime', 'provider', fallback='') != 'openai_bridge' or
            cfg.get('realtime', 'protocol', fallback='v3') != 'v3' or
            cfg.get('realtime', 'api_key', fallback='') or
            cfg.get('realtime.openai_bridge', 'ca_file', fallback='') != BRIDGE_CA_PATH or
            not re.fullmatch('[a-f0-9]{64}', cfg.get('realtime.openai_bridge', 'token', fallback=''))):
        raise RuntimeError('请使用prepare.py生成的OpenAI音箱INI，API Key只放在中转电脑')
    selected_keywords = cfg.get('wakeup', 'keywords_file', fallback='')
    if (cfg.get('realtime.openai_bridge', 'profile', fallback='') in ('parent_demo', 'child_tutor') and
            selected_keywords != FAMILY_KEYWORDS_PATH):
        raise RuntimeError('此陪练模式需要「你好里奥」唤醒词，请生成新的配对目录')
    cert = a.bridge_ca.read_bytes()
    if len(cert) > 65536 or not re.fullmatch(
            rb'\s*-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\r\n]+-----END CERTIFICATE-----\s*', cert):
        raise RuntimeError('请提供单张PEM格式的公开CA证书')
    ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).load_verify_locations(cadata=cert.decode('ascii'))
    files = {'config.ini': ini, 'openai-bridge-ca.crt': cert}
    with tarfile.open(a.package) as archive:
        def member(name, limit):
            entries = [entry for entry in archive.getmembers() if entry.name == 'oh2p/' + name]
            if len(entries) != 1 or not entries[0].isfile() or not 0 < entries[0].size <= limit:
                raise RuntimeError('音箱应用安装包缺少必需文件或格式错误：' + name)
            return archive.extractfile(entries[0]).read()
        binary = member('xiaoai_plus_speaker', 96 * 1024 * 1024)
        if b'invalid realtime.openai_bridge.host' not in binary:
            raise RuntimeError('安装包中的音箱程序不含OpenAI中转支持，请使用本分支的应用包')
        files['xiaoai_plus_speaker'] = binary
        if selected_keywords == FAMILY_KEYWORDS_PATH:
            keywords = member('keywords/' + FAMILY_KEYWORDS, 16384).replace(b'\r\n', b'\n')
            source = Path(__file__).resolve().parents[1] / 'xiaoai-plus' / 'keywords' / FAMILY_KEYWORDS
            if keywords != source.read_bytes().replace(b'\r\n', b'\n'):
                raise RuntimeError('应用包的唤醒词与本版本不匹配，请使用配套发布文件')
            files[FAMILY_KEYWORDS] = keywords
    return files

def update_bridge_application(a, files):
    status = precheck(a, len(files['xiaoai_plus_speaker']))
    if 'EXISTING_INSTALL' not in status.splitlines():
        raise RuntimeError('OpenAI更新仅适用于已安装原项目的音箱')
    print(status)
    check = 'cd ' + APP + ' && test -x xiaoai_plus_speaker && test -f boot.sh && test -d assets && test -f config.ini'
    if FAMILY_KEYWORDS in files:
        check += ' && test -d keywords && test ! -L keywords'
    ssh(a, check)
    if a.check_only:
        return
    stage = ssh(a, 'umask 077; mktemp -d ' + APP + '/bridge-update-XXXXXX').strip()
    if not re.fullmatch(re.escape(APP) + '/bridge-update-[A-Za-z0-9]+', stage):
        raise RuntimeError('不能创建音箱应用更新目录')
    # Write and validate all new files before replacing any installed file. Keep an
    # rollback directory for each application file replaced in this update.
    lock = APP + '/.bridge-update-lock'
    try:
        for name, data in files.items():
            mode = '700' if name == 'xiaoai_plus_speaker' else '600'
            target = stage + '/' + name
            ssh(a, 'set -eu; umask 077; cat > ' + target + '; chmod ' + mode + ' ' + target, data, timeout=90)
        if not a.skip_arm_checks:
            ssh(a, 'cd ' + stage + ' && ./xiaoai_plus_speaker --check-config -c config.ini >/dev/null')
        ssh(a, 'umask 077; mkdir ' + lock)
    except Exception:
        ssh(a, 'rm -f ' + ' '.join(stage + '/' + name for name in files) + ' && rmdir ' + stage)
        raise
    switch = r'''
set -eu
umask 077
cd "$1"
stage=$2
mkdir "$stage/previous"
cp -p xiaoai_plus_speaker config.ini "$stage/previous/"
if [ -f assets/openai-bridge-ca.crt ]; then cp -p assets/openai-bridge-ca.crt "$stage/previous/"; fi
wordfile=keywords_nihao_liao.txt
if [ -f "$stage/$wordfile" ]; then
  test -d keywords && test ! -L keywords || exit 1
  test ! -L "keywords/$wordfile" || exit 1
  if [ -e "keywords/$wordfile" ]; then
    test -f "keywords/$wordfile" || exit 1
    cp -p "keywords/$wordfile" "$stage/previous/$wordfile"
  fi
  touch "$stage/previous/update-keywords"
fi
touch "$stage/previous/complete"
$STOP_APP
mv "$stage/openai-bridge-ca.crt" assets/openai-bridge-ca.crt
if [ -f "$stage/$wordfile" ]; then mv "$stage/$wordfile" "keywords/$wordfile"; fi
mv "$stage/xiaoai_plus_speaker" xiaoai_plus_speaker
mv "$stage/config.ini" config.ini
'''
    try:
        print('旧版应用备份：' + stage + '/previous')
        ssh(a, 'sh -c ' + shlex.quote(switch.replace('$STOP_APP', STOP_MANAGED_APP)) + ' sh ' + APP + ' ' + stage)
        if not a.skip_arm_checks:
            offset = int(ssh(a, 'wc -c < ' + APP + '/xiaoai_plus.log 2>/dev/null || echo 0').strip())
            ssh(a, '/bin/sh ' + APP + '/boot.sh </dev/null >/dev/null', timeout=90)
            wait_ready(a, offset)
    except Exception:
        restore = r'''
set -eu
cd "$1"
backup=$2/previous
test -f "$backup/complete" || exit 0
$STOP_APP
cp -p "$backup/xiaoai_plus_speaker" "$2/restore-speaker"
cp -p "$backup/config.ini" "$2/restore-config"
if [ -f "$backup/openai-bridge-ca.crt" ]; then
  cp -p "$backup/openai-bridge-ca.crt" "$2/restore-ca"
  mv "$2/restore-ca" assets/openai-bridge-ca.crt
else
  rm -f assets/openai-bridge-ca.crt
fi
mv "$2/restore-speaker" xiaoai_plus_speaker
wordfile=keywords_nihao_liao.txt
if [ -f "$backup/update-keywords" ]; then
  if [ -f "$backup/$wordfile" ]; then
    cp -p "$backup/$wordfile" "$2/restore-keywords"
    mv "$2/restore-keywords" "keywords/$wordfile"
  else
    rm -f "keywords/$wordfile"
  fi
fi
mv "$2/restore-config" config.ini
if [ "$3" = restart ]; then /bin/sh "$PWD/boot.sh" </dev/null >/dev/null; fi
'''
        restart = 'simulate' if a.skip_arm_checks else 'restart'
        ssh(a, 'sh -c ' + shlex.quote(restore.replace('$STOP_APP', STOP_MANAGED_APP)) + ' sh ' + APP + ' ' + stage + ' ' + restart, timeout=90)
        raise
    finally:
        ssh(a, 'rmdir ' + lock)

def config(a):
    key=LOCAL/'volc_key'
    if stat.S_IMODE(key.stat().st_mode)!=0o600: raise RuntimeError('.local/volc_key必须0600')
    value=key.read_text().strip()
    if not value or '\n' in value: raise RuntimeError('invalid key file')
    cfg=configparser.ConfigParser(interpolation=None);cfg.read(ROOT/'xiaoai-plus/config.ini.example')
    cfg['realtime']['api_key']=value
    if a.child: cfg['memory']['child_names']=', '.join(a.child)
    cfg['memory']['enabled']='off'
    if a.memory_server:
        secret=a.device_secret_file
        if secret is None or stat.S_IMODE(secret.stat().st_mode)!=0o600: raise RuntimeError('记忆设备密钥文件须0600')
        value=secret.read_text().strip()
        if not re.fullmatch('[0-9a-fA-F]{64}',value): raise RuntimeError('设备密钥须64位hex')
        cfg['memory'].update({'enabled':'on','server_url':a.memory_server,'device_secret':value})
    p=LOCAL/'config.ini'
    with p.open('w') as f:cfg.write(f)
    p.chmod(0o600);return p

def content(a,package):
    stage=LOCAL/'install';stage.mkdir(exist_ok=True,mode=0o700)
    with tarfile.open(package) as t:
        for m in t.getmembers():
            rel=Path(m.name)
            if rel.parts[0]!='oh2p' or '..' in rel.parts or m.issym() or m.islnk(): raise RuntimeError('unsafe package entry')
            if not m.isfile():continue
            p=stage.joinpath(*rel.parts[1:]);p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            p.write_bytes(t.extractfile(m).read());p.chmod(0o600)
    model=LOCAL/'kws.tar.bz2';download(MODEL_URL,model,MODEL_SHA)
    assets=stage/'assets';assets.mkdir(exist_ok=True,mode=0o700)
    with tarfile.open(model) as t:
        for out,name in [('encoder.onnx','encoder-epoch-13-avg-2-chunk-8-left-64.int8.onnx'),('decoder.onnx','decoder-epoch-13-avg-2-chunk-8-left-64.onnx'),('joiner.onnx','joiner-epoch-13-avg-2-chunk-8-left-64.int8.onnx'),('tokens.txt','tokens.txt'),('en.phone','en.phone')]:
            m=t.getmember('sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20/'+name)
            (assets/out).write_bytes(t.extractfile(m).read());(assets/out).chmod(0o600)
    download(CA_URL,assets/'ca-certificates.crt',CA_SHA)
    shutil.copyfile(config(a),stage/'config.ini');(stage/'config.ini').chmod(0o600)
    return stage

def log_scope(offset):
    log=APP+'/xiaoai_plus.log'
    return ('if [ -f '+log+' ]; then if [ "$(wc -c < '+log+')" -lt '+str(offset)+
            ' ]; then cat '+log+'; else tail -c +'+str(offset+1)+' '+log+'; fi; fi')

def wait_ready(a, offset):
    end=time.monotonic()+35
    while time.monotonic()<end:
        text=ssh(a,log_scope(offset))
        if 'app components started' in text and 'kws keywords: 1 wake, 6 exit' in text:
            return
        time.sleep(1)
    raise RuntimeError('启动35秒内未出现两条就绪日志')

def install(a):
    package=a.package or LOCAL/'xiaoai-doubao-oh2p-v0.1.0.tar.gz'
    if a.check_only:
        size=package.stat().st_size if package.exists() else PACKAGE_SIZE
        print(precheck(a,size));return
    if not a.package:download(PACKAGE_URL,package,PACKAGE_SHA)
    if sha(package)!=(a.package_sha or PACKAGE_SHA): raise RuntimeError('package SHA-256 mismatch')
    print(precheck(a,package.stat().st_size))
    stage=content(a,package)
    stamp=datetime.now().strftime('%Y%m%d-%H%M%S')
    # Copy only the items this installer replaces; never recurse into earlier rollbacks.
    ssh(a,"set -eu; umask 077; if [ -d "+APP+" ]; then mkdir "+APP+'/rollback-'+stamp+"; for f in xiaoai_plus_speaker assets keywords config.ini config.ini.example boot.sh LICENSE; do if [ -e "+APP+'/"$f" ]; then cp -pR '+APP+'/"$f" '+APP+'/rollback-'+stamp+'/; fi; done; else mkdir '+APP+'; fi; chmod 700 '+APP)
    ssh(a,"if [ -f "+APP+"/guardian.pid ]; then p=$(cat "+APP+"/guardian.pid); kill \"$p\" 2>/dev/null || true; fi; p=$(pidof xiaoai_plus_speaker || true); if [ -n \"$p\" ]; then kill $p; fi")
    for p in sorted(stage.rglob('*')):
        if not p.is_file():continue
        target=APP+'/'+p.relative_to(stage).as_posix()
        mode='700' if p.name in ('xiaoai_plus_speaker','boot.sh') else '600'
        ssh(a,'set -eu; umask 077; mkdir -p '+shlex.quote(str(Path(target).parent))+'; cat > '+shlex.quote(target)+'; chmod '+mode+' '+shlex.quote(target),p.read_bytes())
    if a.skip_arm_checks:
        print('SIMULATION: skipped ARM check-config, startup, process/log/native/CPU checks');return
    ssh(a,'cd '+APP+'; ./xiaoai_plus_speaker --check-config -c config.ini >/dev/null')
    offset=int(ssh(a,'if [ -f '+APP+'/xiaoai_plus.log ]; then wc -c < '+APP+'/xiaoai_plus.log; else echo 0; fi').strip())
    ssh(a,'/bin/sh '+APP+'/boot.sh </dev/null >/dev/null',timeout=90)
    wait_ready(a,offset)
    result=ssh(a,"set -eu; test -f "+APP+"/xiaoai_plus.log; pidof xiaoai_plus_speaker; pidof mipns-xiaomi; if { "+log_scope(offset)+"; } | grep -Ei 'error|fatal' >/dev/null; then exit 1; fi")
    if len(result.splitlines())<2: raise RuntimeError('speaker/native process missing')
    # Process ticks over wall time measure a full 3-minute idle window; SSH only reads /proc.
    def ticks():
        return [int(x) for x in ssh(a,"pid=$(pidof xiaoai_plus_speaker); set -- $(cat /proc/$pid/stat); echo ${14} ${15}; getconf CLK_TCK 2>/dev/null || echo 100").split()]
    first=ticks();start=time.monotonic();print('保持安静，测量空闲CPU 3分钟。',flush=True)
    for _ in range(18):time.sleep(10);print('.',end='',flush=True)
    last=ticks();avg=100*(last[0]+last[1]-first[0]-first[1])/first[2]/(time.monotonic()-start)
    print('\nidle_cpu_average_percent=%.1f (作者约80%%)'%avg)

def uninstall(a):
    ssh(a,"set -eu; if [ -f "+APP+"/guardian.pid ]; then p=$(cat "+APP+"/guardian.pid); kill \"$p\"; fi; p=$(pidof xiaoai_plus_speaker || true); if [ -n \"$p\" ]; then kill $p; fi; if [ -f "+APP+"/boot.sh ]; then mv "+APP+"/boot.sh "+APP+"/boot.sh.disabled-"+datetime.now().strftime('%Y%m%d-%H%M%S')+"; fi")
    if a.skip_arm_checks: print('SIMULATION: skipped reboot/native process verification');return
    try:ssh(a,'reboot')
    except RuntimeError: pass # SSH disconnect is expected during reboot.
    time.sleep(10)
    for _ in range(12):
        try:
            ssh(a,'! pidof xiaoai_plus_speaker && pidof mipns-xiaomi');return
        except (RuntimeError,subprocess.TimeoutExpired):time.sleep(5)
    raise RuntimeError('重启后未确认原厂进程；请检查米家App')

def entry():
    os.umask(0o077);step=int(sys.argv.pop(1))
    p=StatusParser(description={8:'按米家App MAC寻找同网段音箱，保存SSH指纹并只读检查；首次请核对打印指纹。',9:'更新音箱应用。豆包模式读取.local/volc_key，OpenAI模式使用配对INI和公开CA。--check-only只读，--execute才写入。',10:'停豆包、改名boot.sh并重启回原厂小爱；保留数据；--execute才执行。'}[step],epilog='OK: help complete\nNEXT: 按本步说明操作。',formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('mac',nargs='?',help='米家App中的MAC，08必填；--host仅用于已知地址或本地Docker')
    p.add_argument('--host',help='指定SSH地址，Docker测试用127.0.0.1')
    p.add_argument('--port',type=int,default=22)
    p.add_argument('--key',type=Path,default=Path('~/.ssh/xiaoai_doubao_rsa'))
    p.add_argument('--known-hosts',type=Path,default=LOCAL/'known_hosts')
    p.add_argument('--package',type=Path,help='本地音箱应用安装包（tar.gz）')
    p.add_argument('--package-sha',help='自己编译的安装包的SHA-256；配合 --package 使用，不填则按发布包校验')
    if step == 9:
        p.add_argument('--openai-bridge-config',type=Path,help='prepare.py生成的完整私有INI；更新已安装的音箱应用')
        p.add_argument('--bridge-ca',type=Path,help='配对目录中的公开CA证书，与应用安装包和INI配套使用')
    p.add_argument('--child',action='append',help='孩子名字，可重复 --child Amy --child Ben')
    p.add_argument('--memory-server',help='可选记忆后台URL')
    p.add_argument('--device-secret-file',type=Path,help='可选记忆后台设备密钥文件(0600)')
    p.add_argument('--check-only',action='store_true',help='只读装前检查，不生成配置、不下载、不写设备')
    p.add_argument('--execute',action='store_true',help='允许安装或卸载；默认仅打印命令')
    p.add_argument('--skip-arm-checks',action='store_true',help='仅本地Docker模拟：跳过ARM执行、进程/日志/CPU和重启验收')
    a=p.parse_args()
    bridge_mode = step == 9 and (a.openai_bridge_config or a.bridge_ca)
    payload = None
    if bridge_mode:
        try:
            payload = bridge_payload(a)
        except Exception as e:
            reason = str(e) if isinstance(e, RuntimeError) else type(e).__name__
            print('STOP: ' + reason + '\nNEXT: 检查本地安装包、INI和公开CA')
            sys.exit(1)
    if step!=8 and not a.execute and not a.check_only:
        if bridge_mode:
            print('OK: 本地OpenAI应用更新包、INI和CA校验通过，未连接音箱')
            return
        print('ssh: '+('备份/data/xiaoai-plus；拷贝程序和配置；--check-config；启动boot.sh' if step==9 else 'kill豆包；mv boot.sh；reboot'))
        print('OK: dry run; no SSH commands\nNEXT: 核对参数后添加 --execute');return
    try:
        if step!=8 and not a.host:
            saved=json.loads((LOCAL/'speaker.json').read_text());a.host=saved['host'];a.port=saved['port']
        if not a.check_only and not bridge_mode:LOCAL.mkdir(mode=0o700,exist_ok=True)
        if step==8:discovery(a)
        elif bridge_mode:update_bridge_application(a, payload)
        elif step==9:install(a)
        else:uninstall(a)
        print('OK: '+('装前检查完成' if a.check_only else str(step)+' complete'))
        wake_hint = '按配置中的唤醒词呼叫音箱' if bridge_mode else '对音箱说“豆包豆包”'
        if bridge_mode and FAMILY_KEYWORDS in payload:
            wake_hint = '在电脑上启动对应的陪练中转，再对音箱说“你好里奥”'
        print('NEXT: '+{8:'开通火山并创建.local/volc_key，再运行 bash setup/09-install.sh --execute',9:wake_hint if not a.check_only else '检查通过；需要安装时添加 --execute',10:'试喊“小爱同学”，在米家App确认正常'}[step])
    except Exception as e:
        # Never render exception payloads that could contain generated configuration.
        reason=str(e) if isinstance(e,RuntimeError) else type(e).__name__
        print('STOP: '+reason+'\nNEXT: 检查原因；主机指纹不符时停止并核对设备');sys.exit(1)

if __name__=='__main__':
    if len(sys.argv)==1 or sys.argv[1] in ('-h','--help'):
        print('Internal SSH helper: use 08/09/10 scripts with --help.\nOK: help complete\nNEXT: Run setup/08-find-speaker.sh --help')
    else: entry()
