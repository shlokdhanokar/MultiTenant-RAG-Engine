import io

import docx

from phase1_upload.chunker import generate_semantic_chunks, group_content_by_topic
from phase1_upload.docx_parser import analyze_docx_layout


def test_a_table_stays_under_its_own_heading():
    document = docx.Document()
    document.add_heading("Prices", level=1)
    table = document.add_table(rows=3, cols=2)
    for row, cells in zip(table.rows, [("Service", "Price"), ("Haircut", "Rs 300"), ("Hair services", "")]):
        for cell, text in zip(row.cells, cells):
            cell.text = text
    table.rows[2].cells[0].merge(table.rows[2].cells[1])
    document.add_heading("About", level=1)
    document.add_table(rows=1, cols=2).rows[0].cells[0].text = "Parking"
    document.add_heading("Payment", level=1)
    document.add_paragraph("UPI and cash")
    buffer = io.BytesIO()
    document.save(buffer)

    layout = analyze_docx_layout(buffer.getvalue())
    chunks = {c["header"]: c["text"] for c in generate_semantic_chunks(group_content_by_topic(layout["semantic_blocks"]))}
    assert chunks == {"Prices": "Service | Price. Haircut | Rs 300. Hair services.",
                      "About": "Parking | not given.", "Payment": "UPI and cash"}
