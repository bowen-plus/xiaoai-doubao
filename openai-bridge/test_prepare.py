import configparser
from pathlib import Path
import socket
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest


class PreparationTest(unittest.TestCase):
    def test_generated_identity_and_configuration(self):
        host = "192.168.10.20"
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "identity"
            command = [sys.executable, Path(__file__).with_name("prepare.py"),
                       host, "--out", target]
            subprocess.run(command, check=True, capture_output=True)
            config = configparser.ConfigParser()
            config.read(target / "config.ini")
            token = (target / "bridge.token").read_text().strip()
            self.assertNotIn("api_key", config["realtime"])
            self.assertEqual(config["realtime.openai_bridge"]["token"], token)
            self.assertEqual(config["realtime.openai_bridge"]["host"], host)
            self.assertEqual((target / "config.ini").stat().st_mode & 0o777, 0o600)
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual((target / "bridge.token").read_text().strip(), token)

            client = ssl.create_default_context(cafile=str(target / "openai-bridge-ca.crt"))
            client.verify_flags |= ssl.VERIFY_X509_STRICT
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.load_cert_chain(target / "bridge.crt", target / "bridge.key")
            a, b = socket.socketpair()
            a.settimeout(3)
            b.settimeout(3)

            def transmit():
                with server.wrap_socket(a, server_side=True) as stream:
                    stream.sendall(b"OK")

            thread = threading.Thread(target=transmit)
            thread.start()
            try:
                with client.wrap_socket(b, server_hostname=host) as stream:
                    self.assertIn(("DNS", host), stream.getpeercert()["subjectAltName"])
                    self.assertEqual(stream.recv(2), b"OK")
            finally:
                thread.join()


if __name__ == "__main__":
    unittest.main()
