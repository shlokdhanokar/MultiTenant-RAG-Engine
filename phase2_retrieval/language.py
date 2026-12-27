"""
Language detection for customer messages and knowledge-base documents.

Deterministic, because it runs on every message: script detection for Indian
languages, and a word list for Hinglish (Hindi typed in Latin letters), which
langdetect cannot recognise and script checks report as English.
"""
import re
import unicodedata

# Unicode character-name prefix -> language name.
_SCRIPT_LANGUAGES = {
    "DEVANAGARI": "Hindi", "TELUGU": "Telugu", "TAMIL": "Tamil",
    "KANNADA": "Kannada", "BENGALI": "Bengali", "GUJARATI": "Gujarati",
    "MALAYALAM": "Malayalam", "GURMUKHI": "Punjabi",
}

_LANGDETECT_NAMES = {
    "ar": "Arabic", "ur": "Urdu", "ru": "Russian", "ja": "Japanese",
    "ko": "Korean", "zh-cn": "Chinese", "zh-tw": "Chinese",
}

# One of these is enough: none is an ordinary English word.
_HINGLISH_STRONG = set("""
    kya kaise kaisa kaisi kab kahan kahaan kyun kyu kyon kaun kitna kitne kitni
    kidhar konsa kaunsa kaunsi konsi hai hain hoga hogi honge hota hoti hote
    nahi nhi nahin nahi chahiye chahie chaiye mujhe muje mereko mera meri hum
    humein hume hamare hamara aap aapka aapke aapki aapko tumhara batao
    bataiye bataye btao batana karo karna karein karte karta karti kardo krna
    krte sakta sakte sakti milega milegi milta milti milte wala wali wale raha
    rahe rahi liye abhi aaj lekin kyunki toh aur accha acha achha theek thik
    bahut bohot bahot haan khula khuli khulta khulte dikhao dikhaiye bhejo
    bhejiye dijiye kijiye dedo lagega lagta lagte padega zyada thoda thodi
    chalega chalegi chalta ayega aayega aayegi jayega jayegi jaega karega karenge
    denge dega degi lenge rehta rehti rehte dukaan
    baje subah shaam raat parso lagau lagaun karun karoon karwana krwana
    pehle uska uski iska iski unka apna apni apne yeh woh kuch kaafi
""".split())

# Short or ambiguous with English words, names or products; two are needed.
_HINGLISH_WEAK = set("""
    ka ki ke ko se mein mere bata ho hu hun tha thi na ji ek din kal paisa paise
    rupaye dukan daam kam log ghar wo ye sab koi bhai bhaiya yaar bas
    kar namaste namaskar shukriya dhanyavad kripya bhi par mil bhej hua hui
""".split())

# Telugu typed in English letters, common in Hyderabad. One is enough.
_TENGLISH = set("""
    entha enta unda undha undi undhi untundi untunda unnaya unnayi unnaru vunda
    kavali kaavali ekkada eppudu ela enduku evaru cheppandi chepandi chestara
    chesthara chestaru istara isthara ivvandi meeru meeku meedi memu maaku naaku
    ledu ledha kudurutunda avutunda avuthundi ayyindi vastunda vasthunda
    vestara vesthara chestaaru isthaaru dorukutunda dorukuthunda teesukuntara teriche terustaru
""".split())


def _dominant_script_language(text):
    """Language of a non-Latin message, or None when it is mostly Latin."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return None
    non_latin = {}
    for c in letters:
        script = unicodedata.name(c, "").split(" ")[0]
        if script != "LATIN":
            non_latin[script] = non_latin.get(script, 0) + 1
    # Counted over letters only, so emoji, the rupee sign and curly quotes
    # never make an English message look like another language.
    if sum(non_latin.values()) / len(letters) < 0.3:
        return None
    script = max(non_latin, key=non_latin.get)
    if script in _SCRIPT_LANGUAGES:
        return _SCRIPT_LANGUAGES[script]
    try:
        from langdetect import detect
        return _LANGDETECT_NAMES.get(detect(text))
    except Exception:
        return None


def is_hinglish(text):
    words = set(re.findall(r"[a-z]+", (text or "").lower()))
    return bool(words & _HINGLISH_STRONG) or len(words & _HINGLISH_WEAK) >= 2


def is_tenglish(text):
    return bool(set(re.findall(r"[a-z]+", (text or "").lower())) & _TENGLISH)


def detect_message_language(text):
    """'English', 'Hinglish', 'Tenglish', 'Hindi', 'Telugu', ... for a customer message."""
    script_language = _dominant_script_language(text or "")
    if script_language:
        return script_language
    if is_tenglish(text):
        return "Tenglish"
    return "Hinglish" if is_hinglish(text) else "English"


def detect_document_language(text):
    """
    Language of a knowledge-base document. Never Hinglish: an English price
    list full of Hindi product names must stay English.
    """
    return _dominant_script_language(text or "") or "English"
