"""A candidate's declared result axes, sources and output bindings. No task data."""
class EngineeringModel:
    """Injected into the generator. Keep this class self-contained for task Python."""

    def __init__(self):
        self.cases=[]
        self.fields=[]
        self.required=[]
        self.examples={}
        self.results={}
        self.sources={}
        self.links=[]
        self.zero_notes={}
        self.verification_required=False

    @staticmethod
    def _label(x):
        if not isinstance(x,str) or not x.strip() or len(x)>300:
            raise ValueError("provide a nonempty bounded identifier or source locator")
        return x.strip()

    @staticmethod
    def _num(x):
        import math
        if type(x) not in (int,float) or not math.isfinite(x):
            raise ValueError("expected a finite scalar, check shape and units")
        return x

    def plan(self, cases, fields, requirements=(), *, verify=False):
        """Each planned case must supply every field. Use a separate ID for each load state."""
        if self.cases or self.results:
            raise ValueError("declare one plan before reporting results")
        def distinct(items):
            if not isinstance(items,(list,tuple)) or len(items)>512:
                raise ValueError("expected a bounded list")
            labels=[self._label(i) for i in items]
            if len(set(labels))!=len(labels):
                raise ValueError("duplicate ID in engineering plan")
            return labels
        self.cases,self.fields,self.required=map(distinct,(cases,fields,requirements))
        if not self.cases or not self.fields or len(self.cases)*len(self.fields)>8192:
            raise ValueError("empty or excessive case/field matrix")
        self.verification_required=bool(verify)

    def example(self,name,actual,reference,atol,unit,source):
        name=self._label(name)
        actual,reference,atol=map(self._num,(actual,reference,atol))
        if atol<0 or name in self.examples:
            raise ValueError("example needs a unique name and nonnegative tolerance")
        passed=abs(actual-reference)<=atol
        self.examples[name]=dict(passed=passed,actual=actual,reference=reference,atol=atol,
                                 unit=self._label(unit),source=self._label(source))
        if not passed:
            raise ValueError(f"verification example {name} failed, actual {actual}, expected {reference} +/- {atol}")
        return actual

    def result(self,case,field,value,unit,source,shape=()):
        """Reject broadcasting, missing nodes, inconsistent units and nonfinite results."""
        if case not in self.cases or field not in self.fields:
            raise ValueError("declare this case and field first")
        if self.verification_required and not self.examples:
            raise ValueError("run the issued verification example before the full solve")
        if any(not e["passed"] for e in self.examples.values()):
            raise ValueError("unresolved verification example")
        if not isinstance(shape,(list,tuple)) or len(shape)>4 or any(type(n)!=int or n<1 for n in shape):
            raise ValueError("expected a positive shape such as (nodes, dimensions)")
        def checked(x,dims):
            if not dims:
                return self._num(x)
            if not isinstance(x,(list,tuple)) or len(x)!=dims[0]:
                raise ValueError(f"shape mismatch for {case}/{field}, expected {tuple(shape)}, got {type(x).__name__}")
            return [checked(y,dims[1:]) for y in x]
        data=checked(value.tolist() if hasattr(value,"tolist") else value,shape)
        unit=self._label(unit)
        for row in self.results.values():
            if field in row and (row[field]["unit"]!=unit or row[field]["shape"]!=list(shape)):
                raise ValueError(f"unit or shape changed across cases for {field}")
        row=self.results.setdefault(case,{})
        if field in row:
            raise ValueError("duplicate case/field result")
        row[field]=dict(value=data,unit=unit,source=self._label(source),shape=list(shape))
        return data

    def cite(self,requirement,document,clause,revision):
        if requirement not in self.required or requirement in self.sources:
            raise ValueError("expected a unique requirement ID from the plan")
        self.sources[requirement]=dict(document=self._label(document),
             clause=self._label(clause),revision=self._label(revision))

    def value(self,case,field,*index):
        data=self.results[case][field]["value"]
        for i in index:
            if type(i)!=int or i<0 or not isinstance(data,list) or i>=len(data):
                raise ValueError(f"invalid result index {index} for {case}/{field}")
            data=data[i]
        return data

    def bind(self,case,field,member,locator,atol=0,*,index=()):
        """Bind one canonical value to an XLSX Sheet!B3, CSV row,column, JSON path or text label."""
        if self._num(atol)<0 or len(self.links)>=16384:
            raise ValueError("invalid binding tolerance or too many bindings")
        value=self._num(self.value(case,field,*index))
        self.links.append(dict(case=case,field=field,index=list(index),member=self._label(member),
                               locator=self._label(locator),value=value,atol=atol))
        return value

    def explain_zero(self,member,sheet,reason):
        self.zero_notes[self._label(member)+"/"+self._label(sheet)]=self._label(reason)

    def save(self,path):
        import json
        from pathlib import Path
        if not (self.cases or self.examples or self.zero_notes):
            return
        missing=[c+"/"+q for c in self.cases for q in self.fields if q not in self.results.get(c,{})]
        if missing:
            raise ValueError("missing solver results "+str(missing[:8]))
        if self.verification_required and not self.examples or any(not x["passed"] for x in self.examples.values()):
            raise ValueError("verification example not passed")
        if len(self.links)!=len({(x["member"],x["locator"]) for x in self.links}):
            raise ValueError("duplicate output location")
        data=json.dumps(vars(self),allow_nan=False,separators=(",",":"))
        if len(data.encode())>8*1024**2:
            raise ValueError("engineering record exceeds 8 MiB")
        Path(path).write_text(data,encoding="utf8")
