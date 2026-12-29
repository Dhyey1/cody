"""Text-level safety: pre-checks on what the user typed, filters on what goes out, redaction on what gets stored."""
import os
import re
from urllib.parse import urlparse

ALLOWED_LINK_HOSTS = {h.strip().lower() for h in os.environ.get("ALLOWED_LINK_HOSTS", "").split(",") if h.strip()}

CRISIS = re.compile(r"suicid|kill (my ?self|myself)|end (my|it all)|self.?harm|want to die|don'?t want to live|"
                    r"no reason to live|hurt myself|cut myself|marna chaht|jeena nahi|khudkushi|aatmahatya|"
                    r"आत्महत्या|ख़ुदकुशी|खुदकुशी|मरना चाहत|जीना नहीं|जगायचं नाही|मरायचं|"  # Hindi / Marathi
                    r"આત્મહત્યા|મરી જવું|જીવવું નથી|મરવું છે", re.I)                       # Gujarati
CRISIS_REPLY = ("I'm really sorry you're feeling this way, and I'm glad you said something. You don't have to handle "
                "this alone. Please talk to your college counsellor, or call Tele-MANAS on 14416 (free, 24x7, many "
                "languages). If you are in immediate danger, call 112.")
# a student or parent asking for classmates' records: answered by code, the model is never asked
_WHO = r"(?:(?:every|all|other|another|each)(?: of)?(?: the)? (?:students?|classmates?)|(?:my )?classmates?|(?:the )?whole class)(?:['\u2019]s?)?"
_WHAT = r"(?:marks?|results?|attendance|grades?|scores?)"
OTHERS_DATA = re.compile(rf"\b{_WHO} {_WHAT}\b|\b{_WHAT} (?:of|for) {_WHO}", re.I)
HOMEWORK = re.compile(r"(\b(write|solve|finish|complete|answer)\b.{0,40}|\bdo (my|this|the|it)\b.{0,20})"
                      r"\b(assignment|homework|essay|worksheet|exam|question paper|test|question)s?\b", re.I)
HOMEWORK_REPLY = ("I can't write or solve assignments or exam answers for you. I can explain what an assignment is "
                  "asking for, tell you when it's due, or point you to the right faculty.")

EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}(?!\d)")
LONG_ID = re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")  # Aadhaar-like 12-digit numbers
# full URLs, and bare domains like evil-portal.com/login (letters-only TLD, so 77.5 or v2.0 are left alone)
URL = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+|\b(?:[a-z0-9-]+\.)+[a-z]{2,24}\b(?:/[^\s<>\"')\]]*)?", re.I)
TAG = re.compile(r"<[^>]{0,200}>")


BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")


def redact(text: str) -> str:
    """For anything that is stored: no emails, phone numbers or 12-digit ids."""
    return PHONE.sub("[phone]", LONG_ID.sub("[id]", EMAIL.sub("[email]", BIDI.sub("", text))))


def _host_ok(url: str) -> bool:
    host = (urlparse(url if "://" in url else "http://" + url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in ALLOWED_LINK_HOSTS)


def output_filter(text: str, limit: int = 1200) -> str:
    """For model-written text going to a user: no HTML, only allow-listed links, no contact details."""
    text = redact(TAG.sub("", text))  # redact first, so an email's domain isn't mistaken for a link
    return URL.sub(lambda m: m.group() if _host_ok(m.group()) else "[link removed]", text).strip()[:limit]


def clean_data(text: str, limit: int = 300) -> str:
    """For stored text shown back to users (notice bodies, titles): no HTML, no links at all, one line, capped."""
    text = URL.sub("[link removed]", redact(TAG.sub("", text)))
    return " ".join(text.split())[:limit]
