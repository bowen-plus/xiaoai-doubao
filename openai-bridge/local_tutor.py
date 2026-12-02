"""Short offline lessons. Only aggregate progress is saved on this computer."""

import argparse
import base64
from contextlib import contextmanager
from dataclasses import dataclass
import json
import os
from pathlib import Path
import random
import subprocess
import tempfile


SUBJECTS = {"english": "英语", "math": "数学", "reading": "中文阅读"}
LEVELS = ("起步", "再想一步", "小挑战")
SESSION_LENGTH = 5


@dataclass(frozen=True)
class Card:
    passage: str
    question: str
    answer: str
    others: tuple
    hint: str
    why: str


# All questions and feedback are local. Each level introduces one longer
# sentence or one more reasoning step. Answers always have two distractors.
ENGLISH = (
    (
        Card("apple", "哪个词和它是一个意思？", "苹果", ("小猫", "球"), "想一想水果。", "apple 是苹果。"),
        Card("jump", "你会做哪个动作？", "跳一下", ("坐下", "闭眼"), "两个脚可以一起离开地面。", "jump 是跳。"),
        Card("red", "你会选哪种颜色？", "红色", ("蓝色", "黄色"), "想一想草莓的颜色。", "red 是红色。"),
        Card("fish", "它通常在哪里游？", "水里", ("树上", "天空"), "它用鳍帮助自己游动。", "fish 是鱼，鱼在水里游。"),
    ),
    (
        Card("My bag is blue.", "书包是什么颜色？", "蓝色", ("黑色", "绿色"), "最后一个词说的是颜色。", "blue 是蓝色，所以书包是蓝色的。"),
        Card("The cat is under the chair.", "小猫在哪儿？", "椅子下面", ("椅子上面", "门外"), "注意表示位置的 under。", "under the chair 就是椅子下面。"),
        Card("I have two pens.", "说话的人有几支笔？", "两支", ("一支", "三支"), "听一听 pens 前面的词。", "two 是二，two pens 是两支笔。"),
        Card("Please open the door.", "你能帮忙做什么？", "开门", ("关窗", "开灯"), "door 就是门。", "open the door 是开门。"),
    ),
    (
        Card("First I wash my hands. Then I eat.", "哪件事先做？", "洗手", ("吃饭", "喝水"), "first 后面说的是第一件事。", "First I wash my hands. 我先洗手。"),
        Card("I put on my coat because it is cold.", "为什么穿上外套？", "天气很冷", ("想游泳", "肚子饿了"), "because 后面会说原因。", "it is cold 表示天气很冷。"),
        Card("Sam has an apple. He gives it to Mia.", "现在谁拿着苹果？", "米娅", ("萨姆", "两人都没有"), "gives it to 表示把它给某个人。", "Sam 把苹果给了 Mia，现在是米娅拿着。"),
        Card("I like pears, but my sister likes bananas.", "妹妹喜欢什么？", "香蕉", ("梨", "桃子"), "but 后面说的是妹妹。", "my sister likes bananas 表示妹妹喜欢香蕉。"),
    ),
)

READING = (
    (
        Card("小猫趴在窗边。", "谁趴在窗边？", "小猫", ("小狗", "小鱼"), "再读一遍句子的开头。", "句子开头的“小猫”告诉我们是谁。"),
        Card("小雨把黄帽子戴在头上。", "帽子是什么颜色？", "黄色", ("白色", "绿色"), "找一找“帽子”前面的字。", "“黄帽子”说明帽子是黄色。"),
        Card("圆圆在院子里拍球。", "圆圆在做什么？", "拍球", ("看书", "洗手"), "找一找句子里的动作。", "“拍球”就是圆圆在做的事。"),
        Card("桌子上放着一杯水。", "水杯在哪里？", "桌上", ("门口", "书包里"), "句子的开头说了地点。", "“桌子上”告诉我们水杯的位置。"),
    ),
    (
        Card("小树先系好鞋带，再到操场跑步。", "他先做了什么？", "系鞋带", ("跑步", "拍皮球"), "注意“先”和“再”。", "“先”后面说的是第一件事。"),
        Card("风把纸吹到了地上。阿禾弯下腰，把纸捡起来。", "阿禾弯腰做什么？", "捡纸", ("捡树叶", "系鞋带"), "再读第二句的最后几个字。", "第二句写着“把纸捡起来”。"),
        Card("小安把苹果给了爷爷，把梨给了妹妹。", "谁拿到了梨？", "妹妹", ("爷爷", "小安"), "找到“梨”字，再读它后面的字。", "“把梨给了妹妹”说明妹妹拿到了梨。"),
        Card("下雨了。小乐从包里拿出一把伞，撑开了。", "小乐从哪里拿出伞？", "包里", ("树上", "柜子里"), "注意“从”后面的词。", "“从包里”说明伞原先在包里。"),
    ),
    (
        Card("太阳落山了，天慢慢暗下来。小禾打开了台灯。", "小禾最可能为什么开灯？", "想看得清楚", ("想把雨停住", "想给花浇水"), "天暗下来时，周围有什么变化？", "天暗了，开灯可以看清东西。"),
        Card("路上有个水坑。小兔绕过去，鞋子还是干干的。", "鞋子为什么没湿？", "它绕开了水坑", ("它跳进水坑", "它洗了鞋子"), "想一想“绕过去”是怎样走。", "它绕开水坑，没有踩到水。"),
        Card("窗台上的叶子垂下来了，土摸起来干干的。爷爷提来了水壶。", "爷爷接下来最可能做什么？", "给植物浇水", ("给窗户贴纸", "把叶子画下来"), "想一想干干的土需要什么。", "土干了，水壶里的水可以浇给植物。"),
        Card("地上有一串湿脚印，一直通向门口。小狗刚从雨里回来。", "脚印最可能是谁留下的？", "小狗", ("桌子", "树叶"), "找一找谁刚从雨里走回来。", "雨里回来的小狗脚是湿的，走过会留下脚印。"),
    ),
)


def math_card(level, rng):
    high = (5, 10, 20)[level]
    total = rng.randint(2, high)
    part = rng.randint(1, total - 1)
    left = total - part
    if rng.choice((True, False)):
        passage = f"盒子里有 {left} 支笔，又放进 {part} 支。"
        question = "现在一共有几支笔？"
        number = total
        hint = f"从 {left} 开始，往后数 {part} 下。"
        why = f"把两部分合在一起，{left} 加 {part} 等于 {total}。"
    else:
        passage = f"盘子里有 {total} 颗枣，吃掉了 {part} 颗。"
        question = "还剩几颗枣？"
        number = left
        hint = f"从 {total} 开始，往前倒数 {part} 下。"
        why = f"从原来的数量里减掉吃掉的，{total} 减 {part} 等于 {left}。"
    distractors = rng.sample([v for v in range(max(0, number - 2), number + 3) if v != number], 2)
    return Card(passage, question, str(number), tuple(map(str, distractors)), hint, why)


def initial():
    return {skill: {"level": 0, "streak": 0, "tried": 0, "independent": 0} for skill in SUBJECTS}


def load_progress(path):
    try:
        with path.open(encoding="utf-8") as source:
            data = json.load(source)
    except FileNotFoundError:
        return initial()
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("skills"), dict):
        raise ValueError("invalid progress")
    result = initial()
    for skill, dest in result.items():
        item = data["skills"].get(skill)
        if not isinstance(item, dict):
            raise ValueError("missing skill")
        for field in dest:
            value = item.get(field)
            if type(value) is not int or value < 0:
                raise ValueError("invalid counter")
            dest[field] = value
        if dest["level"] >= len(LEVELS) or dest["streak"] >= 3 or dest["independent"] > dest["tried"]:
            raise ValueError("invalid skill record")
    return result


def current_progress(path):
    try:
        return load_progress(path), True
    except (ValueError, RecursionError):
        return initial(), False


@contextmanager
def locked(path):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.with_suffix(".lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX)
        yield  # Closing the descriptor releases the lock, including on failure.


def update(skill, independent, solved):
    skill["tried"] += 1
    skill["independent"] += int(independent)
    if independent:
        skill["streak"] += 1
        if skill["streak"] == 3:
            skill["level"] = min(len(LEVELS) - 1, skill["level"] + 1)
            skill["streak"] = 0
    else:
        skill["streak"] = 0
        if not solved:
            skill["level"] = max(0, skill["level"] - 1)


def record(path, skill, independent, solved):
    with locked(path):
        data, _ = current_progress(path)
        update(data[skill], independent, solved)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                             prefix=".practice-", delete=False) as output:
                tmp = Path(output.name)
                json.dump({"version": 1, "skills": data}, output)
            os.replace(tmp, path)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        return data


SPEECH_SCRIPT = """
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding($false)
$payload = ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
try {
    $s.Rate = -1
    $voices = @($s.GetInstalledVoices() | Where-Object { $_.Enabled })
    $used = $false
    $missing = $false
    foreach ($part in $payload.parts) {
        $voice = $voices | Where-Object { $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq $part.language } | Select-Object -First 1
        if ($null -ne $voice) {
            $s.SelectVoice($voice.VoiceInfo.Name)
            $s.Speak([string]$part.text)
            $used = $true
        } else { $missing = $true }
    }
    if (!$used) { exit 3 }
    if ($missing) { exit 4 }
} finally { $s.Dispose() }
"""


class Narrator:
    def __init__(self, enabled):
        self.enabled = enabled and os.name == "nt"
        self.reported_missing_voice = False
        self.exe = Path(os.environ.get("SystemRoot", "C:/Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"

    def speak(self, parts):
        if not self.enabled:
            return
        command = base64.b64encode(SPEECH_SCRIPT.encode("utf-16-le")).decode("ascii")
        payload = json.dumps({"parts": [{"language": lang, "text": text} for lang, text in parts]},
                             ensure_ascii=False)
        try:
            process = subprocess.run([str(self.exe), "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
                                     input=payload.encode("utf-8"),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45)
            if process.returncode == 4:
                if not self.reported_missing_voice:
                    print("Windows 缺少这道题所用的一种语言的声音，未朗读的部分请看屏幕。")
                    self.reported_missing_voice = True
                return
            if process.returncode:
                raise OSError("speech unavailable")
        except (OSError, subprocess.TimeoutExpired):
            self.enabled = False
            print("本机朗读暂时不可用，可以看文字继续。")


def choose_question(skill, level, seen, rng):
    if skill == "math":
        for _ in range(12):
            result = math_card(level, rng)
            if result.passage not in seen:
                break
    else:
        cards = (ENGLISH if skill == "english" else READING)[level]
        unused = [card for card in cards if card.passage not in seen]
        result = rng.choice(unused or cards)
    seen.add(result.passage)
    return result


def ask_number(prompt, choices):
    while True:
        try:
            value = input(prompt).strip()
        except EOFError:
            return "0"
        if value in choices:
            return value
        print("输入屏幕上的数字，再按回车。")


def do_practice(path, narrator, rng):
    print("\n小学伴 · 本地练习\n1 练英语    2 玩数学    3 读中文    4 混合练习    0 结束")
    choice = ask_number("我想选：", {"0", "1", "2", "3", "4"})
    if choice == "0":
        return
    try:
        progress, valid = current_progress(path)
        if not valid:
            print("原有进度无法读取。这次从起步练习开始，完成一题后会重建进度。")
    except OSError:
        progress = initial()
        print("本次先使用临时进度。")
    print(f"这一轮有 {SESSION_LENGTH} 题。随时按 0 离开，按 8 再读一遍。")
    seen, subjects_this_round = set(), []
    for n in range(SESSION_LENGTH):
        if choice == "4":
            # First let the child try all three, then revisit a weaker skill.
            choices = [s for s in SUBJECTS if s not in subjects_this_round]
            if not choices:
                choices = [s for s in SUBJECTS if s != subjects_this_round[-1]]
            rng.shuffle(choices)
            skill = min(choices, key=lambda s: (progress[s]["level"], progress[s]["streak"], progress[s]["tried"]))
        else:
            skill = tuple(SUBJECTS)[int(choice) - 1]
        subjects_this_round.append(skill)
        level = progress[skill]["level"]
        card = choose_question(skill, level, seen, rng)
        answers = [card.answer, *card.others]
        rng.shuffle(answers)
        print(f"\n第 {n+1} 题  ·  {SUBJECTS[skill]}  ·  {LEVELS[level]}\n{card.passage}\n{card.question}")
        print("    ".join(f"{i}. {answer}" for i, answer in enumerate(answers, 1)))
        lang = "en" if skill == "english" else "zh"
        parts = [("zh", f"第{n+1}题"), (lang, card.passage), ("zh", card.question),
                 ("zh", "。".join(f"选项{i}，{a}" for i, a in enumerate(answers, 1)))]
        narrator.speak(parts)
        wrong = set()
        while True:
            value = ask_number("我选：", {"0", "1", "2", "3", "8"})
            if value == "0":
                print("今天先练到这里，已经完成的题目算进练习进度。")
                return
            if value == "8":
                print(card.passage, card.question)
                narrator.speak(parts)
                continue
            if value in wrong:
                print("刚才试过这个啦，换一个再看看。")
                continue
            solved = answers[int(value) - 1] == card.answer
            if solved or wrong:
                message = ("答对了！" if solved else f"一起看看：答案是“{card.answer}”。") + card.why
                print(message)
                narrator.speak([("zh", message)])
                break
            wrong.add(value)
            print("再试一次。", card.hint)
            narrator.speak([("zh", card.hint)])
        independent = solved and not wrong
        try:
            progress = record(path, skill, bool(independent), solved)
        except OSError:
            update(progress[skill], bool(independent), solved)
            print("这题已完成，进度暂时只能保留到关闭程序。")
    print("五道题完成啦！让我们休息一下。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-voice", action="store_true", help="quiet text-only mode")
    default = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share") / "XiaoAI-OpenAI/local-tutor/progress.json"
    parser.add_argument("--progress", type=Path, default=default, help="local progress file")
    args = parser.parse_args()
    try:
        do_practice(args.progress, Narrator(not args.no_voice), random.Random())
    except KeyboardInterrupt:
        print("\n下次见！")


if __name__ == "__main__":
    main()
