"""
Generate crisp multi-resolution Windows .ico faithfully inspired by DOFLogin.exe:
Flaming orange-gold 'DF' emblem inside a metallic gear ring with cyan inner aura.
"""
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

out = Path(__file__).resolve().parent / "app_icon.ico"
preview = Path(__file__).resolve().parent / "app_icon_preview.png"
out.parent.mkdir(parents=True, exist_ok=True)

S = 512  # 2x supersampling for razor-sharp antialiasing
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
cx, cy = S // 2, S // 2

# 1. Metallic gear ring (16 teeth, matching DOFLogin.exe silhouette)
gear = Image.new("RGBA", (S, S), (0, 0, 0, 0))
gd = ImageDraw.Draw(gear)
r_outer = 236
r_base = 204
teeth = 16
pts = []
for i in range(teeth * 4):
    ang = (i / (teeth * 4)) * 2 * math.pi - math.pi / 2
    r = r_outer if (i % 4 in (1, 2)) else r_base
    pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
gd.polygon(pts, fill=(92, 98, 108, 255), outline=(42, 46, 54, 255))

# Inner dark metallic bevel + cyan arcane glow ring
gd.ellipse([cx - 190, cy - 190, cx + 190, cy + 190], fill=(15, 23, 34, 255), outline=(140, 152, 168, 255), width=8)
img = Image.alpha_composite(img, gear)

# 2. Cyan-teal inner aura glow (matching DOFLogin cyan rim)
glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
gld = ImageDraw.Draw(glow)
gld.ellipse([cx - 178, cy - 178, cx + 178, cy + 178], outline=(34, 211, 238, 235), width=20)
glow = glow.filter(ImageFilter.GaussianBlur(10))
img = Image.alpha_composite(img, glow)

rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
rd = ImageDraw.Draw(rim)
rd.ellipse([cx - 174, cy - 174, cx + 174, cy + 174], fill=(10, 26, 38, 220), outline=(56, 224, 245, 220), width=7)
img = Image.alpha_composite(img, rim)

# 3. Stylized flaming 'D' + 'F' slash strokes (orange-red -> bright gold)
emblem_glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
egd = ImageDraw.Draw(emblem_glow)

# 'D' outer sweeping blade
d_outer = [
    (68, 52), (170, 62), (242, 104), (274, 164), (266, 224),
    (220, 272), (144, 286), (112, 266), (142, 184), (166, 118),
    (178, 198), (156, 234), (206, 220), (222, 178), (200, 128), (138, 92)
]
# 'F' sweeping blade + golden tail
f_blade = [
    (232, 262), (288, 206), (392, 194), (476, 216), (378, 238),
    (306, 248), (286, 272), (396, 266), (430, 288), (344, 304),
    (272, 316), (228, 444), (176, 466), (204, 344), (214, 286)
]

egd.polygon(d_outer, fill=(249, 115, 22, 200))
egd.polygon(f_blade, fill=(251, 191, 36, 200))
emblem_glow = emblem_glow.filter(ImageFilter.GaussianBlur(12))
img = Image.alpha_composite(img, emblem_glow)

fg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
fd = ImageDraw.Draw(fg)
fd.polygon(d_outer, fill=(234, 88, 12, 255), outline=(60, 18, 6, 255))
# Inner hot-orange highlight on D
d_inner = [(100, 68), (168, 76), (226, 112), (252, 164), (244, 212), (208, 248), (150, 258), (136, 246), (196, 234), (228, 194), (218, 134), (156, 94)]
fd.polygon(d_inner, fill=(251, 146, 60, 255))

fd.polygon(f_blade, fill=(245, 158, 11, 255), outline=(60, 18, 6, 255))
# Golden blade core highlight on F tail
f_inner = [(248, 270), (294, 222), (396, 208), (304, 234), (274, 282), (372, 278), (262, 302), (218, 428), (192, 442), (222, 326)]
fd.polygon(f_inner, fill=(254, 240, 138, 255))

img = Image.alpha_composite(img, fg)

final = img.resize((256, 256), Image.Resampling.LANCZOS)
final.save(preview, format="PNG")
final.save(out, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("NEW DOFLOGIN-STYLE ICON SAVED:", out)
