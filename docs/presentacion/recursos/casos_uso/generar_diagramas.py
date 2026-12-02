from pathlib import Path
from math import atan2, cos, sin, pi

from PIL import Image, ImageDraw, ImageFont


OUT = Path(__file__).parent
SCALE = 2
INK = "#111111"
MUTED = "#444444"
BG = "#ffffff"
FONT = "C:/Windows/Fonts/arial.ttf"
FONT_BOLD = "C:/Windows/Fonts/arialbd.ttf"


def font(size, bold=False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size * SCALE)


def pt(xy):
    return tuple(int(v * SCALE) for v in xy)


def canvas(width, height, title, subtitle):
    image = Image.new("RGB", (width * SCALE, height * SCALE), BG)
    draw = ImageDraw.Draw(image)
    draw.text(pt((70, 38)), title, font=font(31, True), fill=INK)
    draw.text(pt((70, 87)), subtitle, font=font(18), fill=MUTED)
    draw.line([pt((70, 128)), pt((width - 70, 128))], fill=INK, width=2 * SCALE)
    return image, draw


def centered(draw, box, lines, size=22, bold=False):
    x0, y0, x1, y1 = box
    if isinstance(lines, str):
        lines = [lines]
    face = font(size, bold)
    gap = 7
    heights = [draw.textbbox((0, 0), line, font=face)[3] / SCALE for line in lines]
    total = sum(heights) + gap * (len(lines) - 1)
    y = (y0 + y1 - total) / 2
    for line, height in zip(lines, heights):
        draw.text(pt(((x0 + x1) / 2, y)), line, font=face, fill=INK, anchor="mt")
        y += height + gap


def rectangle(draw, box, lines, size=22):
    draw.rounded_rectangle([pt(box[:2]), pt(box[2:])], radius=13 * SCALE,
                           outline=INK, width=2 * SCALE, fill=BG)
    centered(draw, box, lines, size)


def ellipse(draw, box, lines, size=21):
    draw.ellipse([pt(box[:2]), pt(box[2:])], outline=INK, width=2 * SCALE, fill=BG)
    centered(draw, box, lines, size, bold=True)


def diamond(draw, cx, cy, half_w, half_h, lines, size=20):
    vertices = [(cx, cy - half_h), (cx + half_w, cy),
                (cx, cy + half_h), (cx - half_w, cy)]
    draw.polygon([pt(p) for p in vertices], outline=INK, fill=BG, width=2 * SCALE)
    centered(draw, (cx - half_w + 18, cy - half_h + 14,
                    cx + half_w - 18, cy + half_h - 14), lines, size)


def arrow(draw, points, label=None, label_xy=None):
    points = [pt(p) for p in points]
    draw.line(points, fill=INK, width=2 * SCALE, joint="curve")
    x0, y0 = points[-2]
    x1, y1 = points[-1]
    angle = atan2(y1 - y0, x1 - x0)
    wing = 13 * SCALE
    spread = pi / 6
    triangle = [(x1, y1),
                (x1 - wing * cos(angle - spread), y1 - wing * sin(angle - spread)),
                (x1 - wing * cos(angle + spread), y1 - wing * sin(angle + spread))]
    draw.polygon(triangle, fill=INK)
    if label:
        draw.text(pt(label_xy), label, font=font(17, True), fill=INK,
                  stroke_width=4 * SCALE, stroke_fill=BG)


def cu01():
    image, d = canvas(1400, 1150, "CU01  Acceder al sistema",
                      "Actor: usuario registrado  |  Resultado: sesión autorizada o rechazo del acceso")
    ellipse(d, (595, 170, 805, 225), "Inicio")
    rectangle(d, (490, 275, 910, 355), ["Ingresar correo", "y contraseña"])
    diamond(d, 700, 450, 155, 72, ["¿Credenciales", "correctas?"])
    rectangle(d, (1020, 410, 1320, 490), ["Rechazar acceso:", "credenciales inválidas"], 19)
    diamond(d, 700, 640, 190, 77, ["¿Cuenta activa y", "empresa activa", "si aplica?"], 18)
    rectangle(d, (1020, 600, 1320, 680), ["Rechazar acceso:", "cuenta o empresa inactiva"], 18)
    rectangle(d, (490, 765, 910, 835), "Emitir token JWT")
    rectangle(d, (490, 885, 910, 955), "Registrar acceso en auditoría", 20)
    ellipse(d, (555, 1020, 845, 1080), "Acceso concedido")

    arrow(d, [(700, 225), (700, 275)])
    arrow(d, [(700, 355), (700, 378)])
    arrow(d, [(855, 450), (1020, 450)], "No", (927, 417))
    arrow(d, [(700, 522), (700, 563)], "Sí", (720, 531))
    arrow(d, [(890, 640), (1020, 640)], "No", (943, 607))
    arrow(d, [(700, 717), (700, 765)], "Sí", (720, 727))
    arrow(d, [(700, 835), (700, 885)])
    arrow(d, [(700, 955), (700, 1020)])
    image.save(OUT / "CU01_acceder_al_sistema.png", dpi=(180, 180))


def cu02():
    image, d = canvas(1400, 1430, "CU02  Registrar cliente y equipo",
                      "Actor: usuario con permisos  |  El equipo es opcional y siempre pertenece al cliente")
    ellipse(d, (595, 165, 805, 220), "Inicio")
    rectangle(d, (490, 265, 910, 345), ["Ingresar datos del cliente", "y empresa si es superadmin"], 20)
    diamond(d, 700, 450, 180, 70, ["¿Datos válidos y", "documento disponible?"])
    rectangle(d, (1030, 410, 1330, 490), ["Corregir datos o", "documento duplicado"], 19)
    rectangle(d, (490, 560, 910, 630), "Guardar cliente")
    diamond(d, 700, 755, 160, 75, ["¿Registrar", "un equipo?"])
    ellipse(d, (75, 715, 425, 795), "Cliente registrado", 20)
    rectangle(d, (490, 870, 910, 950), ["Ingresar tipo, marca, modelo", "y otros datos del equipo"], 19)
    diamond(d, 700, 1050, 185, 72, ["¿Cliente accesible y", "fotografía válida?"])
    rectangle(d, (1030, 1010, 1330, 1090), ["Rechazar cliente ajeno", "o fotografía inválida"], 19)
    rectangle(d, (490, 1175, 910, 1245), "Guardar equipo")
    ellipse(d, (530, 1310, 870, 1370), "Cliente y equipo registrados", 18)

    arrow(d, [(700, 220), (700, 265)])
    arrow(d, [(700, 345), (700, 380)])
    arrow(d, [(880, 450), (1030, 450)], "No", (949, 417))
    arrow(d, [(700, 520), (700, 560)], "Sí", (720, 529))
    arrow(d, [(700, 630), (700, 680)])
    arrow(d, [(540, 755), (425, 755)], "No", (475, 723))
    arrow(d, [(700, 830), (700, 870)], "Sí", (720, 836))
    arrow(d, [(700, 950), (700, 978)])
    arrow(d, [(885, 1050), (1030, 1050)], "No", (950, 1017))
    arrow(d, [(700, 1122), (700, 1175)], "Sí", (720, 1132))
    arrow(d, [(700, 1245), (700, 1310)])
    image.save(OUT / "CU02_registrar_cliente_y_equipo.png", dpi=(180, 180))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    cu01()
    cu02()
