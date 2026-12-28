"""Conservative lexical retrieval over a small, local fictional catalogue."""
import json
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever

KNOWLEDGE = Path(__file__).resolve().parents[2] / "data" / "mock_knowledge.json"
ALIASES = {
    "ac": "acs एसी",
    "fridge": "refrigerator refrigerators fridges फ्रिज फ़्रिज रेफ्रिजरेटर",
    "inspection": "inspect inspecting checking checkup जांच जाँच निरीक्षण इंस्पेक्शन jaanch janch",
    "price": ("charge charges fees fee cost costs pricing bill kitna kitni kitne kharcha kharch "
              "paisa paise लगेगा लगेंगे कितना कितनी कितने खर्च खर्चा कीमत शुल्क चार्ज फीस"),
    "repair": "repairs repairing fix मरम्मत रिपेयर marammat",
    "total": "final कुल पूरा poora pura",
    "hours": "timings timing घंटे",
    "time": "समय टाइम samay",
    "service": "सेवा सर्विस services",
    "appliance": "appliances उपकरण",
    "support": "supported cover covered",
    "reschedule": "rescheduling रिशेड्यूल",
    "appointment": "booking visit slot अपॉइंटमेंट",
    "change": "बदलें badlu badlun",
}
WORDS = {word: key for key, words in ALIASES.items() for word in words.split()}
FILLERS = set("""
    what which do does are is will can could would you i my your me our the a an for of
    please tell about it be at
    hai hain hoga hogi kya ka ki ke ko aap aapke aapki mujhe mein batao bataye lagta lagega lagenge
    है हैं होगा होगी क्या का की के को आप आपकी आपके मुझे में बताइए बताएं
""".split())
QUESTION_START = re.compile(
    r"^(?:what|which|why|where|when|who|how|can|could|would|will|does|do|is|are|should|tell me|"
    r"kya|kaise|kab|kahan|क्या|कैसे|कब|कहाँ)(?:\s|$)"
)
PARTS = re.compile(r"\s+(?:and|also|aur|और|&|plus)\s+|[?？;।]|[.,](?=\s)")


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def terms(text):
    text = re.sub(r"[.,!?।:;'\"()/\-]", " ", normalize(text))
    text = " ".join(text.split()).replace("how much", "price")
    text = text.replace("air conditioners", "ac").replace("air conditioner", "ac")
    text = text.replace("वॉशिंग मशीन", "washing machine").replace("washing machines", "washing machine")
    return frozenset(WORDS.get(word, word) for word in text.split() if word not in FILLERS)


def is_question(text):
    """Recognize questions before cloud extraction, including common unpunctuated requests."""
    text = normalize(text)
    tokens = terms(text)
    markers = {"क्या", "kya", "kaise", "कैसे", "kab", "कब", "कौन"}
    return bool("?" in text or QUESTION_START.match(text) or "price" in tokens
                or {"service", "hours"} <= tokens or markers.intersection(text.split()))


class Catalogue(BaseRetriever):
    documents: list[Document]

    def _get_relevant_documents(self, query: str, *, run_manager) -> list[Document]:
        # An extra meaningful word can change a policy or fee. Require full coverage.
        query_terms = terms(query)
        return [doc for doc in self.documents if query_terms and query_terms in doc.metadata["topics"]]


def load_catalogue(path=KNOWLEDGE):
    entries = json.loads(path.read_text(encoding="utf-8"))["entries"]
    return Catalogue(documents=[
        Document(id=row["id"], page_content=row["answer"],
                 metadata={"topics": [terms(topic) for topic in row["topics"]]})
        for row in entries
    ])


CATALOGUE = load_catalogue()


@dataclass(frozen=True)
class Answer:
    text: str
    source_ids: list[str]
    reason: str | None = None


def answer(question, catalogue=CATALOGUE):
    """Quote only unambiguous entries. Escalate the entire turn if any part is unresolved."""
    found = {}
    unknown = False
    repair_cost = False
    for part in PARTS.split(normalize(question)):
        if not part.strip():
            continue
        matches = catalogue.invoke(part)
        if len(matches) == 1:
            doc = matches[0]
            found[doc.id] = doc.page_content
        else:
            unknown = True
            tokens = terms(part)
            if "price" in tokens and tokens.intersection({"repair", "total"}):
                repair_cost = True

    messages = list(found.values())
    reason = None
    if unknown or not found:
        if repair_cost:
            messages.append("I don't know the total repair cost. The price list covers inspection only.")
            reason = "The price list has no total repair cost."
        else:
            messages.append("I don't know the answer to the remaining question." if found
                            else "I don't know the answer from the available information.")
            reason = "The FAQ and price list do not cover the entire question."
        messages.append("I've recorded this for human review.")
    return Answer(" ".join(messages), list(found), reason)
