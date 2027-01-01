"""One mail account: read new mail over IMAP, send replies over SMTP.

Every connection is encrypted and checked. Nothing here decides what to send.
"""

from __future__ import annotations

import imaplib
import re
import smtplib
import socket
import ssl
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, parseaddr
from html.parser import HTMLParser

MAX_BYTES = 200_000
TIMEOUT = 30
HELLO = "[127.0.0.1]"  # Otherwise the name of this computer ends up in every mail.

# address ending -> (IMAP host, SMTP host, page that makes an app password)
SERVICES = {
    ("gmail.com", "googlemail.com"): ("imap.gmail.com", "smtp.gmail.com", "https://myaccount.google.com/apppasswords"),
    ("icloud.com", "me.com", "mac.com"): ("imap.mail.me.com", "smtp.mail.me.com", "https://account.apple.com/account/manage"),
    ("yahoo.com", "ymail.com"): ("imap.mail.yahoo.com", "smtp.mail.yahoo.com", "https://login.yahoo.com/account/security"),
    ("fastmail.com", "fastmail.fm"): ("imap.fastmail.com", "smtp.fastmail.com", "https://app.fastmail.com/settings/security"),
}
NOT_YET = ("outlook.com", "hotmail.com", "live.com", "msn.com")
_ADDRESS = re.compile(r"[^@\s<>\",;:\\()\[\]]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}")


class MailTrouble(Exception):
    """The mailbox could not be used. Nothing was sent."""


class WrongPassword(MailTrouble):
    pass


class Refused(MailTrouble):
    """The mail service said no to this message. It was not sent."""


class Uncertain(Exception):
    """The connection broke while sending. The message may or may not have gone out."""


@dataclass
class Mail:
    uid: int
    message_id: str
    sender: str
    name: str
    subject: str
    text: str
    to: list[str] = field(default_factory=list)
    references: str = ""
    machine: str = ""
    answered: bool = False
    failed_check: bool = False
    attachments: int = 0


def valid_address(text: str) -> bool:
    return bool(_ADDRESS.fullmatch(text or "")) and len(text) < 200


def service_for(address: str) -> tuple[str, str, str] | None:
    domain = address.rsplit("@", 1)[-1].lower()
    return next((row for names, row in SERVICES.items() if domain in names), None)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs) -> None:
        if tag in ("script", "style", "head"):
            self.skip += 1
        elif tag in ("br", "p", "div", "li", "tr"):
            self.out.append("\n")

    def handle_endtag(self, tag) -> None:
        if tag in ("script", "style", "head") and self.skip:
            self.skip -= 1

    def handle_data(self, data) -> None:
        if not self.skip:
            self.out.append(data)


def _body(msg) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, ValueError, KeyError):
        text = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
    if part.get_content_type() == "text/html":
        parser = _Text()
        parser.feed(text)
        text = "".join(parser.out)
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()


def _machine(msg) -> str:
    """Why this mail was not written by a person to this person, or an empty string."""
    sender = parseaddr(str(msg.get("From") or ""))[1].lower()
    if re.match(r"(no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon|postmaster|bounce|notifications?|alerts?)\b", sender):
        return "It comes from an automatic sender."
    if str(msg.get("Auto-Submitted") or "no").strip().lower() != "no" or msg.get("X-Autoreply") or msg.get("X-Autorespond"):
        return "It is an automatic reply."
    if msg.get("List-Id") or msg.get("List-Unsubscribe") or str(msg.get("Precedence") or "").strip().lower() in ("bulk", "list", "junk"):
        return "It is a newsletter or a list."
    if msg.get_content_type() == "multipart/report":
        return "It is a delivery report."
    return ""


def parse(uid: int, raw: bytes, flags: str = "") -> Mail:
    msg = message_from_bytes(raw, policy=policy.default)
    name, sender = parseaddr(str(msg.get("From") or ""))
    people = [addr.lower() for _name, addr in getaddresses([str(value) for value in msg.get_all("To", [])])]
    # The first result header is the one the person's own mail service added.
    verdict = str(next(iter(msg.get_all("Authentication-Results", [])), "")).lower()
    message_id = re.sub(r"\s", "", str(msg.get("Message-ID") or ""))[:400]
    refs = re.findall(r"<[^<>\s]{1,300}>", str(msg.get("References") or ""))[-15:]
    return Mail(
        uid=uid, message_id=message_id, sender=sender.strip().lower(), name=re.sub(r"\s+", " ", name).strip()[:80],
        subject=re.sub(r"\s+", " ", str(msg.get("Subject") or "")).strip()[:200], text=_body(msg), to=people,
        references=" ".join(refs), machine=_machine(msg), answered="\\answered" in flags.lower(),
        failed_check="dmarc=fail" in verdict or ("spf=fail" in verdict and "dkim=pass" not in verdict),
        attachments=sum(1 for _ in msg.iter_attachments()),
    )


def reply_to(mail: Mail, own: str, own_name: str, text: str, message_id: str) -> EmailMessage:
    """A reply goes to the sender of the message and to nobody else."""
    out = EmailMessage(policy=policy.SMTP)
    from email.headerregistry import Address
    user, domain = own.rsplit("@", 1)
    out["From"] = Address(re.sub(r"[\r\n]", " ", own_name), user, domain)
    user, domain = mail.sender.rsplit("@", 1)
    out["To"] = Address("", user, domain)
    subject = mail.subject or "your message"
    out["Subject"] = subject if subject.lower().startswith("re:") else "Re: " + subject
    out["Date"] = formatdate(localtime=True)
    out["Message-ID"] = message_id
    if re.fullmatch(r"<[^<>\s]+>", mail.message_id):
        out["In-Reply-To"] = mail.message_id
        out["References"] = (mail.references + " " + mail.message_id).strip()
    out["Auto-Submitted"] = "auto-replied"
    out.set_content(text)
    return out


class Mailbox:
    def __init__(self, settings: dict, password: str) -> None:
        self.address = str(settings["address"]).lower()
        self.imap_host, self.imap_port = str(settings["imap_host"]), int(settings.get("imap_port") or 993)
        self.smtp_host, self.smtp_port = str(settings["smtp_host"]), int(settings.get("smtp_port") or 465)
        self.password = password

    # Tests replace these two with a local server.
    def _open_imap(self):
        return imaplib.IMAP4_SSL(self.imap_host, self.imap_port, ssl_context=ssl.create_default_context(), timeout=TIMEOUT)

    def _open_smtp(self):
        if self.smtp_port == 465:
            return smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, local_hostname=HELLO, timeout=TIMEOUT, context=ssl.create_default_context())
        smtp = smtplib.SMTP(self.smtp_host, self.smtp_port, local_hostname=HELLO, timeout=TIMEOUT)
        smtp.starttls(context=ssl.create_default_context())
        return smtp

    def _imap(self):
        if not (self.password.isascii() and self.password.isprintable()):
            raise WrongPassword("The mail password has a character mail services do not accept.")
        try:
            box = self._open_imap()
        except (OSError, imaplib.IMAP4.error) as exc:
            raise MailTrouble(f"Could not reach {self.imap_host}.") from exc
        try:
            box.login(self.address, self.password)
        except imaplib.IMAP4.abort as exc:
            raise MailTrouble(f"{self.imap_host} closed the connection.") from exc
        except imaplib.IMAP4.error as exc:
            _quiet(box)
            raise WrongPassword("The mail service refused the address or the password.") from exc
        except OSError as exc:
            raise MailTrouble(f"{self.imap_host} stopped answering.") from exc
        return box

    def _smtp(self):
        try:
            smtp = self._open_smtp()
            smtp.login(self.address, self.password)
            return smtp
        except smtplib.SMTPAuthenticationError as exc:
            raise WrongPassword("The mail service refused the password for sending.") from exc
        except (OSError, smtplib.SMTPException) as exc:
            raise MailTrouble(f"Could not reach {self.smtp_host}.") from exc

    def check(self) -> None:
        """Sign in to both sides. Reads and sends nothing."""
        _quiet(self._imap())
        smtp = self._smtp()
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            pass

    def position(self) -> tuple[int, int]:
        """The mailbox's number and the next message number. Older mail is left alone."""
        box = self._imap()
        try:
            _kind, rows = box.status("INBOX", "(UIDVALIDITY UIDNEXT)")
            text = (rows[0] or b"").decode("ascii", "replace")
            return int(re.search(r"UIDVALIDITY (\d+)", text).group(1)), int(re.search(r"UIDNEXT (\d+)", text).group(1))
        except (imaplib.IMAP4.error, OSError, AttributeError, IndexError) as exc:
            raise MailTrouble("The mail service gave an answer hailports does not understand.") from exc
        finally:
            _quiet(box)

    def fetch(self, uids: str, limit: int = 25) -> list[Mail]:
        """Read messages without marking them as read. uids is '12' or '12:*'."""
        box = self._imap()
        try:
            box.select("INBOX", readonly=True)
            _kind, rows = box.uid("SEARCH", None, "UID", uids)
            first = int(uids.split(":")[0])
            found = sorted(int(part) for part in (rows[0] or b"").split() if int(part) >= first)[:limit]
            out = []
            for uid in found:
                _kind, parts = box.uid("FETCH", str(uid), f"(FLAGS BODY.PEEK[]<0.{MAX_BYTES}>)")
                body = next((part for part in parts if isinstance(part, tuple)), None)
                if body:
                    flags = " ".join(part.decode("latin-1") for part in [body[0], *[p for p in parts if isinstance(p, bytes)]])
                    out.append(parse(uid, body[1], flags))
            return out
        except (imaplib.IMAP4.error, OSError, ValueError, IndexError) as exc:
            raise MailTrouble(f"{self.imap_host} stopped answering.") from exc
        finally:
            _quiet(box)

    def _sent_folder(self, box) -> str:
        _kind, rows = box.list()
        names = []
        for row in rows or []:
            match = re.match(rb'\((.*?)\) (?:"[^"]*"|NIL) (.+)$', row if isinstance(row, bytes) else b"")
            if match:
                name = match.group(2).decode("latin-1").strip()
                if b"\\sent" in match.group(1).lower():
                    return name
                names.append(name)
        return next((name for name in names if name.strip('"').lower() in ("sent", "sent messages", "sent items", "inbox.sent")), "")

    def was_sent(self, message_id: str) -> bool:
        """True only when the Sent folder holds this exact message."""
        box = self._imap()
        try:
            folder = self._sent_folder(box)
            if not folder or box.select(folder, readonly=True)[0] != "OK":
                return False
            _kind, rows = box.uid("SEARCH", None, "HEADER", "Message-ID", f'"{message_id}"')
            return bool((rows[0] or b"").split())
        except (imaplib.IMAP4.error, OSError, IndexError) as exc:
            raise MailTrouble(f"{self.imap_host} stopped answering.") from exc
        finally:
            _quiet(box)

    def send(self, message: EmailMessage) -> None:
        smtp = self._smtp()
        try:
            smtp.send_message(message)
        except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError, smtplib.SMTPHeloError) as exc:
            raise Refused("The mail service refused the message.") from exc
        except (OSError, smtplib.SMTPException) as exc:
            raise Uncertain() from exc
        try:
            smtp.quit()
        except (OSError, smtplib.SMTPException):
            pass

    def file_sent(self, message: EmailMessage, uid: int) -> None:
        """Mark the original as answered and keep a copy. Failing here never causes another send."""
        try:
            box = self._imap()
        except MailTrouble:
            return
        try:
            if box.select("INBOX")[0] == "OK":
                box.uid("STORE", str(uid), "+FLAGS", "(\\Answered)")
            # Gmail files sent mail by itself. Most others do not.
            if "gmail" not in self.imap_host:
                folder = self._sent_folder(box)
                if folder:
                    box.append(folder, "(\\Seen)", None, message.as_bytes())
        except (imaplib.IMAP4.error, OSError):
            pass
        finally:
            _quiet(box)


def _quiet(box) -> None:
    try:
        box.logout()
    except (imaplib.IMAP4.error, OSError, socket.timeout):
        pass
