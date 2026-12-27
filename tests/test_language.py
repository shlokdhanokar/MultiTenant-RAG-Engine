import pytest

from phase2_retrieval.language import detect_document_language, detect_message_language


@pytest.mark.parametrize("text,language", [
    ("Kya resort mein scuba diving hoti hai?", "Hinglish"),
    ("2 HP motor ka price kitna hai?", "Hinglish"),
    ("aap Sunday ko khule ho", "Hinglish"),
    ("uska price?", "Hinglish"),
    ("warranty milegi?", "Hinglish"),
    ("UPI chalega?", "Hinglish"),
    ("Kal 5 baje haircut book kar do", "Hinglish"),
    ("2 HP pump entha andi?", "Tenglish"),
    ("Sunday open untunda?", "Tenglish"),
    ("क्या आप रविवार को खुले हैं?", "Hindi"),
    ("మీ షాప్ ఎప్పుడు తెరుస్తారు?", "Telugu"),
    ("What are your timings?", "English"),
    ("Do you have a yoga mat?", "English"),
    ("Is atta or dal available?", "English"),
    ("Is Dr. Das available today?", "English"),
    ("Is delivery free above ₹500? 😊", "English"),
    ("What’s the price of the café table?", "English"),
    ("👍", "English"),
    ("", "English"),
])
def test_message_language(text, language):
    assert detect_message_language(text) == language


def test_document_with_hindi_product_names_stays_english():
    assert detect_document_language("Price list: atta 5 kg, dal, chawal. Yeh offer sirf Diwali") == "English"
    assert detect_document_language("दुकान सुबह दस बजे खुलती है") == "Hindi"
