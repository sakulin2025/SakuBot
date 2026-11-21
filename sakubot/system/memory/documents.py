"""Stage document text without retaining the full extracted document in memory."""

from io import TextIOWrapper


def document_parts(source, suffix):
    if suffix in ('.txt', '.md'):
        reader = TextIOWrapper(source, encoding='utf-8-sig', newline='')
        try:
            while part := reader.read(65536):
                yield part
        except UnicodeDecodeError:
            raise ValueError('文本文件必须使用 UTF-8 编码') from None
        finally:
            reader.detach()
    elif suffix == '.pdf':
        from pypdf import PdfReader
        reader = PdfReader(source)
        if reader.is_encrypted:
            raise ValueError('不支持加密 PDF')
        for index, page in enumerate(reader.pages):
            if index:
                yield '\n\n'
            yield page.extract_text() or ''
    else:
        from docx import Document
        document = Document(source)
        for index, paragraph in enumerate(document.paragraphs):
            if index:
                yield '\n'
            yield paragraph.text
        yield '\n'
        rows = (row for table in document.tables for row in table.rows)
        for index, row in enumerate(rows):
            if index:
                yield '\n'
            yield ' | '.join(cell.text for cell in row.cells)


def extract_document(path, destination, suffix):
    # Strip outer whitespace without holding the whole extracted text.
    end = 0
    with path.open('rb') as source, destination.open('wb') as text:
        for part in document_parts(source, suffix):
            offset = text.tell()
            if not offset:
                part = part.lstrip()
            trimmed = part.rstrip()
            if trimmed:
                end = offset + len(trimmed.encode())
            text.write(part.encode())
        text.truncate(end)
    if not end:
        raise ValueError('文档没有可提取的文本')


def text_chunks(source):
    chunk = source.read(1800)
    while chunk:
        yield chunk
        if len(chunk) <= 1600:
            return
        chunk = chunk[1600:] + source.read(1600)
