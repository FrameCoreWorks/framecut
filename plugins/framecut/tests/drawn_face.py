"""A drawn face the detector recognises, so the tests need no picture of a real person."""
from PIL import Image, ImageDraw, ImageFilter


def draw_face(size=300, skin=(214, 170, 140), turn=0.0, shut=False, mouth=0.0, smile=0.0):
    """An RGBA head `size` pixels wide; `turn` moves nose, eyes and mouth sideways as a turning head does;
    `shut` closes the eyes, `mouth` (0 to 1) opens the lips, `smile` (0 to 1) lifts the corners of the mouth."""
    s = 4 * size
    head = Image.new('RGBA', (s, round(s * 1.3)))
    d = ImageDraw.Draw(head)
    box = lambda x, y, w, h: tuple(round(v * s) for v in (x - w / 2, y - h / 2, x + w / 2, y + h / 2))
    dark = tuple(round(v * .72) for v in skin)
    d.ellipse(box(.5, .62, .92, 1.2), fill=(70, 48, 36))                       # hair
    d.ellipse(box(.5, .7, .8, 1.12), fill=skin)
    c = .5 + turn * .2
    for side in (-1, 1):
        x = c + side * .17
        d.ellipse(box(x, .62, .2, .1), fill=dark)
        if shut:
            d.ellipse(box(x, .625, .17, .08), fill=tuple(round(v * .9) for v in skin))
            d.arc(box(x, .61, .17, .09), 20, 160, fill=(60, 40, 34), width=s // 70)
        else:
            d.ellipse(box(x, .625, .15, .065), fill=(245, 245, 245))
            d.ellipse(box(x, .625, .066, .066), fill=(40, 30, 26))
        d.rounded_rectangle(box(x, .53, .2, .03), radius=s // 80, fill=(70, 48, 36))
    d.polygon([(round(s * (c + turn * .1)), round(s * .64)), (round(s * (c - .06 + turn * .15)), round(s * .82)), (round(s * (c + .06 + turn * .15)), round(s * .82))], fill=dark)
    if smile:
        d.chord(box(c, .95, .28 + .14 * smile, .09 + .16 * smile), 0, 180, fill=(170, 80, 78))
        d.chord(box(c, .955, .22 + .14 * smile, .04 + .12 * smile), 0, 180, fill=(245, 240, 235))
    else:
        d.ellipse(box(c, .98 + .03 * mouth, .28, .09 + .1 * mouth), fill=(170, 80, 78))
        if mouth:
            d.ellipse(box(c, .98 + .03 * mouth, .2, .1 * mouth), fill=(50, 20, 20))
        else:
            d.line((round(s * (c - .13)), round(s * .98), round(s * (c + .13)), round(s * .98)), fill=(90, 40, 40), width=s // 90)
    return head.filter(ImageFilter.GaussianBlur(s / 160)).resize((size, round(size * 1.3)), Image.Resampling.LANCZOS)
