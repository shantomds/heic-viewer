"""Convert HEIC/HEIF and other images to JPG, PNG or PDF - one file or a batch.

Pure logic with no Tk, so it is easy to test and is reused by the viewer's Convert dialog.
pillow_heif must be registered (register_heif_opener) before HEIC files are opened; the
viewer does this at start-up.
"""
import os

# key -> (file extension, Pillow format name)
FORMATS = {
    "jpg": (".jpg", "JPEG"),
    "png": (".png", "PNG"),
    "pdf": (".pdf", "PDF"),
}


def _open(path):
    from PIL import Image, ImageOps
    img = ImageOps.exif_transpose(Image.open(path))
    if img.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        img = img.convert("RGBA" if ("A" in img.getbands() or "transparency" in img.info) else "RGB")
    img.load()
    return img


def _flatten(img):
    """Composite any transparency onto white, then return RGB (for JPEG and PDF)."""
    from PIL import Image
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        img = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img)
    return img.convert("RGB")


def _unique(path):
    """A path that does not exist yet: "name.jpg" -> "name (2).jpg"."""
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(f"{stem} ({n}){ext}"):
        n += 1
    return f"{stem} ({n}){ext}"


def output_path(src, fmt, out_dir=None):
    ext = FORMATS[fmt][0]
    folder = out_dir or os.path.dirname(os.path.abspath(src))
    return os.path.join(folder, os.path.splitext(os.path.basename(src))[0] + ext)


def convert_one(src, fmt, out_dir=None, quality=95, overwrite=False):
    """Convert one image and return the path written."""
    out = output_path(src, fmt, out_dir)
    if not overwrite:
        out = _unique(out)
    img = _open(src)
    if fmt == "png":
        img.save(out, "PNG")
    elif fmt == "jpg":
        _flatten(img).save(out, "JPEG", quality=quality)
    else:  # pdf
        _flatten(img).save(out, "PDF", resolution=100.0)
    return out


def _combined_pdf_path(paths, out_dir):
    folder = out_dir or os.path.dirname(os.path.abspath(paths[0]))
    name = os.path.basename(folder.rstrip("\\/")) or "images"
    return os.path.join(folder, name + ".pdf")


def convert_many(paths, fmt, out_dir=None, combine=False, quality=95,
                 progress=None, overwrite=False):
    """Convert many images. Returns (outputs, errors) where errors is [(path, message)].

    progress(done, total, path) is called after each file, if given.
    With fmt == "pdf" and combine, all images become one multi-page PDF.
    """
    outputs, errors = [], []

    if fmt == "pdf" and combine and len(paths) > 1:
        pages = []
        for i, p in enumerate(paths):
            try:
                pages.append(_flatten(_open(p)))
            except Exception as exc:
                errors.append((p, str(exc)))
            if progress:
                progress(i + 1, len(paths), p)
        if pages:
            out = _combined_pdf_path(paths, out_dir)
            if not overwrite:
                out = _unique(out)
            pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=100.0)
            outputs.append(out)
        return outputs, errors

    for i, p in enumerate(paths):
        try:
            outputs.append(convert_one(p, fmt, out_dir, quality, overwrite))
        except Exception as exc:
            errors.append((p, str(exc)))
        if progress:
            progress(i + 1, len(paths), p)
    return outputs, errors
