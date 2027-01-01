"""A small mail service for tests: IMAP and SMTP on this computer, with faults that can be switched on."""

import base64
import re
import smtplib
import imaplib
import socketserver
import threading
from email import message_from_bytes, policy
from email.message import EmailMessage

from hailports.mailbox import HELLO, Mailbox

OWN, PASSWORD = "sam@example.org", "app-pass-word-77"


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


class MailService:
    def __init__(self) -> None:
        self.password, self.fault = PASSWORD, ""
        self.number, self.next = 7, 1
        self.inbox: dict[int, dict] = {}
        self.sent: list[bytes] = []       # copies in the Sent folder
        self.delivered: list[tuple[list[str], EmailMessage]] = []
        self.lock = threading.RLock()
        outer = self

        class Imap(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    outer._imap(self)
                except (OSError, ValueError):
                    pass

        class Smtp(socketserver.StreamRequestHandler):
            def handle(self):
                try:
                    outer._smtp(self)
                except (OSError, ValueError):
                    pass

        self.servers = [_Server(("127.0.0.1", 0), kind) for kind in (Imap, Smtp)]
        for server in self.servers:
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.imap_port, self.smtp_port = (server.server_address[1] for server in self.servers)

    def close(self) -> None:
        for server in self.servers:
            server.shutdown()
            server.server_close()

    def box(self, settings=None, password=PASSWORD) -> Mailbox:
        outer = self

        class Local(Mailbox):
            def _open_imap(self):
                if outer.fault == "imap-down":
                    raise OSError("down")
                return imaplib.IMAP4("127.0.0.1", outer.imap_port, timeout=10)

            def _open_smtp(self):
                if outer.fault == "smtp-down":
                    raise OSError("down")
                return smtplib.SMTP("127.0.0.1", outer.smtp_port, local_hostname=HELLO, timeout=10)

        return Local(settings or {"address": OWN, "imap_host": "imap.example.org", "smtp_host": "smtp.example.org"}, password)

    def put(self, text, sender="Ana Lee <ana@example.net>", subject="Question", to=OWN, html=False, attach=b"", **headers) -> int:
        msg = EmailMessage(policy=policy.SMTP)
        msg["From"], msg["To"], msg["Subject"] = sender, to, subject
        with self.lock:
            uid = self.next
            self.next += 1
            msg["Message-ID"] = headers.pop("message_id", f"<m{uid}@example.net>")
            for name, value in headers.items():
                msg[name.replace("_", "-")] = value
            msg.set_content(text, subtype="html" if html else "plain")
            if attach:
                msg.add_attachment(attach, maintype="application", subtype="pdf", filename="a.pdf")
            self.inbox[uid] = {"raw": msg.as_bytes(), "flags": set()}
        return uid

    def _imap(self, io) -> None:
        def say(line):
            io.wfile.write(line + b"\r\n")
        say(b"* OK ready")
        folder = "INBOX"
        while True:
            line = io.rfile.readline()
            if not line:
                return
            tag, _, rest = line.strip().partition(b" ")
            word, _, args = rest.partition(b" ")
            word, text = word.upper(), args.decode("latin-1")
            if word == b"UID":
                sub, _, text = text.partition(" ")
                word = b"UID " + sub.upper().encode()
            with self.lock:
                if word == b"CAPABILITY":
                    say(b"* CAPABILITY IMAP4rev1")
                elif word == b"LOGIN":
                    if text != f'{OWN} "{self.password}"':
                        say(tag + b" NO [AUTHENTICATIONFAILED] no")
                        continue
                elif word == b"STATUS":
                    say(b"* STATUS INBOX (UIDVALIDITY %d UIDNEXT %d)" % (self.number, self.next))
                elif word in (b"SELECT", b"EXAMINE"):
                    folder = text.strip('"')
                    say(b"* %d EXISTS" % len(self.inbox if folder == "INBOX" else self.sent))
                elif word == b"LIST":
                    say(b'* LIST (\\HasNoChildren) "/" "INBOX"')
                    say(b'* LIST (\\HasNoChildren \\Sent) "/" "Sent Things"')
                elif word == b"UID SEARCH":
                    header = re.search(r'HEADER Message-ID "(.+)"', text)
                    if header:
                        found = [n for n, raw in enumerate(self.sent, 1) if message_from_bytes(raw, policy=policy.default)["Message-ID"] == header.group(1)]
                    else:
                        first, _, last = text.split()[-1].partition(":")
                        found = [uid for uid in self.inbox if uid == int(first) or (last and uid >= int(first))]
                        if last and not found and self.inbox:
                            found = [max(self.inbox)]  # Real servers do this for "12:*" when 12 does not exist yet.
                    say(b"* SEARCH " + " ".join(map(str, found)).encode())
                elif word == b"UID FETCH":
                    uid = int(text.split()[0])
                    if uid in self.inbox:
                        raw, flags = self.inbox[uid]["raw"], " ".join(sorted(self.inbox[uid]["flags"]))
                        say(f"* 1 FETCH (UID {uid} FLAGS ({flags}) BODY[]<0> {{{len(raw)}}}".encode())
                        io.wfile.write(raw)
                        say(b")")
                elif word == b"UID STORE":
                    self.inbox[int(text.split()[0])]["flags"].add("\\Answered")
                elif word == b"APPEND":
                    size = int(re.search(r"\{(\d+)\}$", text).group(1))
                    say(b"+ go on")
                    self.sent.append(io.rfile.read(size))
                    io.rfile.readline()
                elif word == b"LOGOUT":
                    say(b"* BYE")
                    say(tag + b" OK done")
                    return
                say(tag + b" OK done")

    def _smtp(self, io) -> None:
        def say(line):
            io.wfile.write(line + b"\r\n")
        say(b"220 ready")
        people: list[str] = []
        signed = False
        while True:
            line = io.rfile.readline().strip()
            if not line:
                return
            word = line.split()[0].upper()
            if word == b"EHLO":
                say(b"250-hello")
                say(b"250 AUTH PLAIN")
            elif word == b"AUTH":
                signed = base64.b64decode(line.split()[2]).decode().split("\0")[1:] == [OWN, self.password]
                say(b"235 ok" if signed else b"535 no")
            elif word == b"MAIL":
                people = []
                say(b"250 ok" if signed else b"530 sign in")
            elif word == b"RCPT":
                people.append(re.search(rb"<(.+?)>", line).group(1).decode())
                say(b"550 no such person" if self.fault == "refuse" else b"250 ok")
            elif word == b"DATA":
                say(b"354 go on")
                body = b""
                while not body.endswith(b"\r\n.\r\n"):
                    body += io.rfile.readline()
                raw = body[:-3].replace(b"\r\n..", b"\r\n.")
                with self.lock:
                    self.delivered.append((people, message_from_bytes(raw, policy=policy.default)))
                    if self.fault == "cut-but-filed":
                        self.sent.append(raw)
                if self.fault.startswith("cut"):
                    return  # Took the mail, then the line went dead.
                say(b"250 taken")
            elif word == b"QUIT":
                say(b"221 bye")
                return
            else:
                say(b"250 ok")
