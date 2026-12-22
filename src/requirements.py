"""Task-local requirement discovery. Only explicitly confirmed rows enter an evidence register."""
import re

class Requirements:
    def __init__(self, brief):
        self.hints=[]
        self.rows={}
        self.scan("brief",brief)

    def scan(self, source, text):
        # Fragments are leads, never evidence. Preserve source order within a document.
        for line in re.split(r"[\r\n]+|(?<=[.!?])\s+",text[:100000]):
            line=" ".join(line.split())
            if re.search(r"\b(?:shall|must|required|maximum|minimum|shall not|at least|at most|limit|capacity|prohibited|exceed)\b|[≤≥]|[<>]=|必须|不得|上限|下限",line,re.I):
                item=(source[:120],line[:240])
                if item not in self.hints and len(self.hints)<512:
                    self.hints.append(item)

    def update(self, rows=(), document="", excerpt="", offset=0):
        if type(offset)!=int or offset<0 or bool(document)!=bool(excerpt):
            raise ValueError("supply document and excerpt together and a nonnegative offset")
        pending=self.rows.copy()
        for row in rows:
            fields=("id","document","clause","revision","rule")
            if any(not isinstance(row.get(k),str) or not 0<len(row[k].strip())<=300 for k in fields):
                raise ValueError("each confirmed row needs id, document, clause, revision and rule")
            key=row["id"].strip()
            pending[key]={k:row[k].strip() for k in fields[1:]}
        if len(pending)>512:
            raise ValueError("consolidate duplicate obligations")
        if excerpt:
            self.scan(document,excerpt)
        self.rows=pending
        return dict(confirmed=len(pending),hints=len(self.hints),offset=offset,
                    leads=self.hints[offset:offset+6],ids=list(pending)[offset:offset+12])

    def summary(self):
        return f"{len(self.rows)} confirmed register rows, {len(self.hints)} possible clauses (review only)"
