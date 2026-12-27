"""
Checks real answers end to end: search, the AI model, language and limits.

Loads a document into a temporary project, asks each question through the same
code WhatsApp uses, and deletes the project afterwards. Uses the model and
database in .env and makes about 25 small model calls (more with --long).

Usage:
    python eval/run_answers.py                      # the sample pump shop
    python eval/run_answers.py eval/client.json     # a client's own questions
    python eval/run_answers.py --free               # as a client on the free AI
    python eval/run_answers.py --free --long        # the same, with a document too long to read whole
"""
import argparse
import io
import json
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


# Pads the document past the size that free mode reads whole, to test its search.
FILLER = [
    (f"Spare part {i}", f"Spare part number SP-{i:03d} is a gasket and bearing set for older pump models. "
     f"It is kept in rack {i} and costs Rs {90 + i * 7}. Bring the old part when ordering so that staff "
     "can match the size, the shaft diameter and the bolt pattern before you pay for the new one.")
    for i in range(1, 31)
]


def _load_document(server, project_id, sections, free=False):
    import docx
    from phase1_upload.chunker import generate_semantic_chunks, group_content_by_topic
    from phase1_upload.ingest import analyze_document

    if isinstance(sections, str):
        with open(sections, "rb") as f:
            content = f.read()
    else:
        document = docx.Document()
        for heading, body in sections:
            document.add_heading(heading, level=1)
            document.add_paragraph(body)
        buffer = io.BytesIO()
        document.save(buffer)
        content = buffer.getvalue()
    if free:
        # Free mode never reads the embeddings, so it can be tested without Gemini.
        server.generate_text_embedding = lambda text, **_: [1.0] * 1536
    layout = analyze_document(content, "eval.docx")
    chunks = generate_semantic_chunks(group_content_by_topic(layout["semantic_blocks"]))
    server.bulk_insert_chunks(
        server.format_mongodb_documents(chunks, "eval.docx", "eval", project_id, "eval"))
    return len(chunks)


def _wait_until_indexed(project_id, expected):
    from database import perform_semantic_retrieval
    from phase2_retrieval.rag_logic import generate_query_embedding
    vector = generate_query_embedding("price")
    for _ in range(60):
        if len(perform_semantic_retrieval(vector, project_id)) >= min(expected, 15):
            return
        time.sleep(1)
    raise SystemExit("The document never became searchable. Does the vector_index exist?")


def _problems(case, result):
    from phase2_retrieval.language import detect_message_language
    text = result["text"].lower()
    found = []
    if result["failed"]:
        return ["the AI service failed"]
    if case.get("answered") is not None and result["answered"] != case["answered"]:
        found.append("should have answered" if case["answered"] else "should have said it doesn't know")
    if not result["answered"] and not any(w in text for w in ("staff", "स्टाफ", "సిబ్బంది")):
        found.append("did not say the staff will reply")
    if case.get("expect") and not any(e.lower() in text for e in case["expect"]):
        found.append(f"missing {case['expect'][0]!r}")
    for phrase in case.get("forbid", []):
        if phrase.lower() in text:
            found.append(f"contains {phrase!r}")
    replied_in = detect_message_language(result["text"])
    if replied_in != case["language"]:
        found.append(f"replied in {replied_in}, not {case['language']}")
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("cases", nargs="?", default=os.path.join(os.path.dirname(__file__), "answers_shop.json"))
    parser.add_argument("--free", action="store_true", help="test the free AI (Groq and keyword search)")
    parser.add_argument("--long", action="store_true", help="add 30 unrelated sections to the document")
    parser.add_argument("--only", help="run only the cases containing this text; separate several with |")
    args = parser.parse_args()
    with open(args.cases, encoding="utf-8") as f:
        spec = json.load(f)

    import server
    from database import db
    from phase2_retrieval.rag_logic import GenerationError

    project_id = f"eval-{uuid.uuid4()}"
    db["adminprojects"].insert_one({"projectId": project_id, "adminId": "eval", "buttons": [],
                                     "aiMode": "free" if args.free else "standard", **spec["project"]})
    failures, seconds, usage = 0, [], []
    cases = [{**c, "turns": [c["query"]]} for c in spec["cases"]] + spec.get("conversations", [])
    if args.only:
        cases = [c for c in cases if any(o in " > ".join(c["turns"]) for o in args.only.split("|"))]
    try:
        sections = spec["document"]
        if isinstance(sections, str):  # a file next to the cases
            sections = os.path.join(os.path.dirname(os.path.abspath(args.cases)), sections)
        elif args.long:
            sections = sections + FILLER
        count = _load_document(server, project_id, sections, args.free)
        if not args.free:
            _wait_until_indexed(project_id, count)
        for number, case in enumerate(cases):
            for turn in case["turns"]:
                start = time.perf_counter()
                try:
                    result = server.core_chat_logic(
                        {"query": turn, "phone": f"eval-{number}"}, {"adminId": "eval"}, project_id)
                except GenerationError as e:
                    result = {"text": str(e)[:200], "answered": False, "failed": True}
                seconds.append(time.perf_counter() - start)
            problems = _problems(case, result)
            failures += bool(problems)
            print(f"{'FAIL' if problems else 'ok  '} {' > '.join(case['turns'])}\n       {result['text']}")
            for problem in problems:
                print(f"       ! {problem}")
        usage = [m for s in db["chathistories"].find({"projectId": project_id})
                 for m in s["messages"] if m["sender"] == "ai"]
    finally:
        db["chunks"].delete_many({"knowledge_base_id": project_id})
        db["chathistories"].delete_many({"projectId": project_id})
        db["reply_counters"].delete_many({"projectId": project_id})
        db["adminprojects"].delete_one({"projectId": project_id})

    seconds.sort()
    print(f"\n{len(cases) - failures}/{len(cases)} passed | median reply {seconds[len(seconds) // 2]:.1f}s "
          f"| slowest {seconds[-1]:.1f}s")
    if usage:
        print(f"Average reply: {sum(m['promptTokens'] for m in usage) // len(usage)} tokens in, "
              f"{sum(m['completionTokens'] for m in usage) // len(usage)} out (search rewrites not included)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
