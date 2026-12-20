"""Bounded page rasterization. Only geometry crops requested by the agent are sent."""
import base64
import inspect
import json
import math
import shlex


def _render(path, page, crop):
    from pathlib import Path
    from io import BytesIO
    import base64
    f=Path(path)
    if f.suffix.lower()==".pdf":
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz
        with fitz.open(f) as doc:
            sheet=doc[page-1]
            r=sheet.rect
            region=fitz.Rect(r.x0+crop[0]*r.width,r.y0+crop[1]*r.height,
                             r.x0+crop[2]*r.width,r.y0+crop[3]*r.height)
            scale=min(5,1152/max(region.width,region.height))
            pixels=sheet.get_pixmap(matrix=fitz.Matrix(scale,scale),clip=region,alpha=False)
            data=pixels.tobytes("jpeg",jpg_quality=78)
    elif f.suffix.lower() in (".jpg",".jpeg",".png",".tif",".tiff",".webp"):
        from PIL import Image
        with Image.open(f) as img:
            if img.width*img.height>64_000_000:
                raise ValueError("use a smaller preview first")
            box=tuple(round(x*s) for x,s in zip(crop,(img.width,img.height)*2))
            patch=img.crop(box).convert("RGB")
            patch.thumbnail((1152,1152))
            buf=BytesIO()
            patch.save(buf,"JPEG",quality=78)
            data=buf.getvalue()
    else:
        raise ValueError("render CAD as PNG first")
    if len(data)>700000:
        raise ValueError("use a tighter crop")
    return data


async def view(session, path, scratch, page=1, crop=None):
    crop=[0,0,1,1] if crop is None else crop
    if (type(page) is not int or page<1 or len(crop)!=4 or
        not all(isinstance(x,(float,int)) and math.isfinite(x) for x in crop)
        or not (0<=crop[0]<crop[2]<=1 and 0<=crop[1]<crop[3]<=1)):
        raise ValueError("expected a one-based page and valid normalized crop")
    dest=scratch+"/region.jpg"
    program=(inspect.getsource(_render)+"\nfrom pathlib import Path\n"
             +"p=Path("+repr(dest)+")\np.parent.mkdir(parents=True,exist_ok=True)\n"
             +"p.write_bytes(_render(*"+repr((path,page,crop))+"))")
    result=await session.exec("python3 -c "+shlex.quote(program),25)
    if result.get("exit_code")!=0:
        raise ValueError("Cannot render this page here. Use text or vector extraction. "
                         +str(result.get("output",""))[-230:])
    data=await session.read_file(dest)
    if len(data)>700000 or not data.startswith(b"\xff\xd8"):
        raise ValueError("invalid JPEG")
    return "data:image/jpeg;base64,"+base64.b64encode(data).decode("ascii")
