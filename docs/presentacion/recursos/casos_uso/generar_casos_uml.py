from pathlib import Path
from math import atan2, cos, sin, pi

from PIL import Image, ImageDraw, ImageFont


OUT = Path(__file__).parent
S = 2
INK = "#111111"
BG = "#ffffff"
FONT = "C:/Windows/Fonts/arial.ttf"
FONT_BOLD = "C:/Windows/Fonts/arialbd.ttf"


def p(x, y):
    return (round(x * S), round(y * S))


def f(size, bold=False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT, size * S)


def base(title, height=920):
    im = Image.new("RGB", (1500 * S, height * S), BG)
    d = ImageDraw.Draw(im)
    d.text(p(65, 40), title, font=f(31, True), fill=INK)
    d.line([p(65, 105), p(1435, 105)], fill=INK, width=2 * S)
    return im, d


def center_text(d, bbox, lines, size=23, bold=False):
    if isinstance(lines, str):
        lines = [lines]
    x0, y0, x1, y1 = bbox
    face = f(size, bold)
    line_h = size * 1.2
    first_y = (y0 + y1 - line_h * len(lines)) / 2 + line_h * 0.49
    for index, line in enumerate(lines):
        d.text(p((x0 + x1) / 2, first_y + index * line_h), line,
               font=face, fill=INK, anchor="mm")


def boundary(d, bbox):
    x0, y0, x1, y1 = bbox
    d.rectangle([p(x0, y0), p(x1, y1)], fill=BG, outline=INK, width=2 * S)
    d.text(p(x0 + 26, y0 + 22), "Sistema de gestión de servicio técnico",
           font=f(22, True), fill=INK)


def use_case(d, bbox, lines, size=22):
    x0, y0, x1, y1 = bbox
    d.ellipse([p(x0, y0), p(x1, y1)], fill=BG, outline=INK, width=2 * S)
    center_text(d, bbox, lines, size)


def actor(d, x, y, label):
    # y is the top of the head.
    d.ellipse([p(x - 22, y), p(x + 22, y + 44)], fill=BG, outline=INK, width=2 * S)
    d.line([p(x, y + 44), p(x, y + 145)], fill=INK, width=2 * S)
    d.line([p(x - 58, y + 85), p(x + 58, y + 85)], fill=INK, width=2 * S)
    d.line([p(x, y + 145), p(x - 53, y + 205)], fill=INK, width=2 * S)
    d.line([p(x, y + 145), p(x + 53, y + 205)], fill=INK, width=2 * S)
    center_text(d, (x - 120, y + 222, x + 120, y + 290), label, 21)


def association(d, a, b):
    d.line([p(*a), p(*b)], fill=INK, width=2 * S)


def include(d, a, b, label_at):
    angle = atan2(b[1] - a[1], b[0] - a[0])
    distance = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
    cursor = 0
    while cursor < distance:
        stop = min(cursor + 10, distance)
        segment = [(a[0] + cursor * cos(angle), a[1] + cursor * sin(angle)),
                   (a[0] + stop * cos(angle), a[1] + stop * sin(angle))]
        d.line([p(*segment[0]), p(*segment[1])], fill=INK, width=2 * S)
        cursor += 18
    tip = p(*b)
    length = 13 * S
    vertices = [tip]
    for shift in (pi / 6, -pi / 6):
        vertices.append((round(tip[0] - length * cos(angle + shift)),
                         round(tip[1] - length * sin(angle + shift))))
    d.line([vertices[1], tip, vertices[2]], fill=INK, width=2 * S)
    d.text(p(*label_at), "«include»", font=f(17), fill=INK,
           anchor="mm", stroke_width=5 * S, stroke_fill=BG)


def note(d, bbox, lines):
    x0, y0, x1, y1 = bbox
    fold = 21
    points = [(x0, y0), (x1 - fold, y0), (x1, y0 + fold),
              (x1, y1), (x0, y1)]
    d.polygon([p(*v) for v in points], fill=BG, outline=INK, width=2 * S)
    d.line([p(x1 - fold, y0), p(x1 - fold, y0 + fold),
            p(x1, y0 + fold)], fill=INK, width=2 * S)
    center_text(d, bbox, lines, 18)


def cu01():
    im, d = base("CU01 · Acceder al sistema")
    boundary(d, (450, 155, 1380, 845))
    actor(d, 225, 340, ["Usuario", "registrado"])
    use_case(d, (565, 365, 900, 475), "Iniciar sesión", 25)
    use_case(d, (1020, 250, 1320, 350), "Validar credenciales", 21)
    use_case(d, (1020, 495, 1320, 595), ["Comprobar cuenta", "y empresa, si aplica"], 20)
    association(d, (285, 430), (565, 420))
    include(d, (865, 382), (1046, 336), (955, 343))
    include(d, (865, 458), (1046, 509), (951, 503))
    note(d, (865, 690, 1305, 780),
         ["Si el acceso es válido, se emite un JWT", "y se registra el ingreso en auditoría."])
    im.save(OUT / "CU01_caso_de_uso_UML.png", dpi=(180, 180))


def cu02():
    im, d = base("CU02 · Registrar cliente y equipo", 990)
    boundary(d, (450, 155, 1380, 915))
    actor(d, 225, 360, ["Personal con", "permisos"])
    use_case(d, (575, 270, 900, 370), "Registrar cliente", 23)
    use_case(d, (575, 540, 900, 640), "Registrar equipo", 23)
    use_case(d, (1020, 270, 1320, 370), ["Verificar documento", "en la empresa"], 20)
    use_case(d, (1020, 540, 1320, 640), ["Vincular equipo", "a un cliente"], 21)
    association(d, (285, 445), (602, 340))
    association(d, (285, 445), (602, 570))
    include(d, (900, 320), (1020, 320), (960, 287))
    include(d, (900, 590), (1020, 590), (960, 557))
    note(d, (775, 745, 1305, 845),
         ["El equipo es opcional al registrar un cliente.",
          "También puede añadirse después a un cliente existente."])
    im.save(OUT / "CU02_caso_de_uso_UML.png", dpi=(180, 180))


def cu03():
    im, d = base("CU03 · Crear y seguir una orden", 1120)
    boundary(d, (450, 155, 1380, 1040))
    actor(d, 225, 430, ["Personal con permiso", "de servicios"])
    use_case(d, (575, 245, 900, 345), "Crear orden", 23)
    use_case(d, (575, 465, 900, 565), "Consultar orden", 23)
    use_case(d, (575, 685, 900, 785), "Actualizar estado", 22)
    use_case(d, (1020, 245, 1320, 345), ["Validar cliente", "y empresa"], 21)
    use_case(d, (1020, 685, 1320, 785), ["Verificar pertenencia", "de la orden"], 20)
    association(d, (285, 515), (575, 295))
    association(d, (285, 515), (575, 515))
    association(d, (285, 515), (575, 735))
    include(d, (900, 295), (1020, 295), (960, 262))
    include(d, (900, 735), (1020, 735), (960, 702))
    note(d, (690, 870, 1315, 975),
         ["El equipo y el responsable son opcionales al crear la orden.",
          "Diagnóstico e importe son opcionales al actualizar el estado.",
          "No se impone una secuencia de estados."])
    im.save(OUT / "CU03_caso_de_uso_UML.png", dpi=(180, 180))


def cu04():
    im, d = base("CU04 · Añadir repuestos y descontar stock", 990)
    boundary(d, (450, 155, 1380, 915))
    actor(d, 225, 340, ["Personal con permiso", "para editar órdenes"])
    use_case(d, (560, 395, 920, 505), ["Añadir repuesto", "a una orden"], 23)
    use_case(d, (1020, 245, 1320, 345), ["Validar producto,", "cantidad y stock"], 20)
    use_case(d, (1020, 400, 1320, 500), "Descontar stock", 21)
    use_case(d, (1020, 555, 1320, 655), ["Registrar consumo", "y salida de inventario"], 20)
    association(d, (285, 425), (560, 450))
    include(d, (871, 413), (1044, 328), (954, 354))
    include(d, (920, 450), (1020, 450), (970, 417))
    include(d, (871, 487), (1044, 571), (951, 546))
    note(d, (780, 745, 1315, 840),
         ["El consumo conserva cantidad y precio aplicado.",
          "Cancelar la orden no repone automáticamente el stock."])
    im.save(OUT / "CU04_caso_de_uso_UML.png", dpi=(180, 180))


def cu05():
    im, d = base("CU05 · Registrar pagos y consultar saldo", 1120)
    boundary(d, (450, 155, 1380, 1040))
    actor(d, 225, 430, ["Personal con permiso", "de pagos"])
    use_case(d, (575, 245, 900, 345), "Consultar saldo", 23)
    use_case(d, (575, 465, 900, 565), "Registrar pago", 23)
    use_case(d, (575, 685, 900, 785), "Anular pago", 23)
    use_case(d, (1020, 245, 1320, 345), ["Calcular total", "y monto pagado"], 21)
    use_case(d, (1020, 465, 1320, 565), ["Validar importe", "y estado de la orden"], 20)
    association(d, (285, 515), (575, 295))
    association(d, (285, 515), (575, 515))
    association(d, (285, 515), (575, 735))
    include(d, (900, 295), (1020, 295), (960, 262))
    include(d, (900, 515), (1020, 515), (960, 482))
    note(d, (760, 870, 1315, 970),
         ["Se admiten pagos parciales dentro del saldo disponible.",
          "Anular un pago requiere permiso de edición; solo los pagos",
          "PAGADO se suman al importe cobrado."])
    im.save(OUT / "CU05_caso_de_uso_UML.png", dpi=(180, 180))


def cu06():
    im, d = base("CU06 · Emitir, consultar y descargar comprobantes", 1120)
    boundary(d, (450, 155, 1380, 1040))
    actor(d, 225, 430, ["Personal con permiso", "de comprobantes"])
    use_case(d, (575, 245, 900, 345), "Emitir comprobante", 22)
    use_case(d, (575, 465, 900, 565), "Consultar comprobante", 21)
    use_case(d, (575, 685, 900, 785), "Descargar comprobante", 21)
    use_case(d, (1020, 245, 1320, 345), ["Validar orden", "sin comprobante previo"], 20)
    use_case(d, (1020, 685, 1320, 785), ["Generar PDF", "en memoria"], 22)
    association(d, (285, 515), (575, 295))
    association(d, (285, 515), (575, 515))
    association(d, (285, 515), (575, 735))
    include(d, (900, 295), (1020, 295), (960, 262))
    include(d, (900, 735), (1020, 735), (960, 702))
    note(d, (760, 870, 1315, 970),
         ["Cada orden admite como máximo un comprobante.",
          "No exige pago completo ni envía datos a SUNAT."])
    im.save(OUT / "CU06_caso_de_uso_UML.png", dpi=(180, 180))


def cu07():
    im, d = base("CU07 · Gestionar licencias de software", 1120)
    boundary(d, (450, 155, 1380, 1040))
    actor(d, 225, 430, ["Personal con permiso", "de licencias"])
    use_case(d, (575, 225, 900, 325), "Registrar licencia", 23)
    use_case(d, (575, 415, 900, 515), "Consultar vigencia", 22)
    use_case(d, (575, 605, 900, 705), "Actualizar licencia", 22)
    use_case(d, (575, 795, 900, 895), "Eliminar licencia", 22)
    use_case(d, (1020, 225, 1320, 325), ["Validar cliente", "y equipo asociados"], 20)
    use_case(d, (1020, 415, 1320, 515), ["Calcular estado", "de vencimiento"], 21)
    association(d, (285, 515), (575, 275))
    association(d, (285, 515), (575, 465))
    association(d, (285, 515), (575, 655))
    association(d, (285, 515), (575, 845))
    include(d, (900, 275), (1020, 275), (960, 242))
    include(d, (900, 465), (1020, 465), (960, 432))
    note(d, (965, 750, 1335, 955),
         ["Cliente y equipo son opcionales.",
          "Antivirus: fechas obligatorias",
          "y sin vigencia permanente.",
          "Sin activación externa."])
    im.save(OUT / "CU07_caso_de_uso_UML.png", dpi=(180, 180))


def cu08():
    im, d = base("CU08 · Administrar empresas y usuarios", 1120)
    boundary(d, (450, 155, 1380, 1040))
    actor(d, 225, 225, "Superadministrador")
    actor(d, 225, 645, ["Administrador", "de empresa"])
    use_case(d, (575, 275, 940, 385), "Administrar empresas", 22)
    use_case(d, (575, 665, 940, 775), "Administrar usuarios", 22)
    association(d, (285, 310), (575, 330))
    association(d, (285, 310), (575, 720))
    association(d, (285, 730), (575, 720))
    note(d, (1000, 270, 1330, 390),
         ["Crear con administrador inicial,", "editar y activar o suspender."])
    note(d, (1000, 660, 1330, 780),
         ["Crear, consultar y modificar", "cuentas, roles y permisos."])
    note(d, (750, 875, 1320, 975),
         ["El administrador opera solo en su empresa.",
          "El superadministrador gestiona usuarios globalmente por API.",
          "Se controla el límite de cuentas de cada empresa."])
    im.save(OUT / "CU08_caso_de_uso_UML.png", dpi=(180, 180))


def cu09():
    im, d = base("CU09 · Capturar fotografías", 1400)
    boundary(d, (430, 155, 1160, 1320))
    actor(d, 215, 480, ["Usuario", "autenticado"])
    actor(d, 1320, 560, ["Persona con", "enlace QR"])
    use_case(d, (580, 240, 1000, 340), "Subir fotografía directa", 22)
    use_case(d, (580, 430, 1000, 530), "Crear sesión de captura QR", 21)
    use_case(d, (580, 620, 1000, 720), "Subir fotografía con enlace QR", 20)
    use_case(d, (580, 810, 1000, 910), "Consultar captura", 22)
    use_case(d, (580, 1000, 1000, 1100), "Asociar foto a un registro", 21)
    association(d, (275, 565), (580, 290))
    association(d, (275, 565), (580, 480))
    association(d, (275, 565), (580, 860))
    association(d, (275, 565), (580, 1050))
    association(d, (1260, 645), (1000, 670))
    note(d, (545, 1180, 1045, 1275),
         ["Sesión QR: 10 minutos y un solo uso.",
          "La imagen se guarda por empresa; su URL es pública."])
    im.save(OUT / "CU09_caso_de_uso_UML.png", dpi=(180, 180))


def cu10():
    im, d = base("CU10 · Consultar indicadores y auditoría por API", 990)
    boundary(d, (450, 155, 1380, 915))
    actor(d, 225, 230, ["Usuario", "autenticado"])
    actor(d, 225, 565, ["Administrador o", "superadministrador"])
    use_case(d, (575, 280, 950, 390), "Consultar indicadores", 22)
    use_case(d, (575, 630, 950, 740), "Consultar auditoría por API", 21)
    use_case(d, (1030, 280, 1330, 390), ["Calcular estadísticas", "de la operación"], 20)
    use_case(d, (1030, 630, 1330, 740), ["Recuperar registros", "de auditoría"], 20)
    association(d, (285, 315), (575, 335))
    association(d, (285, 650), (575, 685))
    include(d, (950, 335), (1030, 335), (990, 302))
    include(d, (950, 685), (1030, 685), (990, 652))
    note(d, (795, 800, 1330, 875),
         ["La API entrega hasta 100 registros recientes.",
          "La pantalla de auditoría aún usa datos de ejemplo."])
    im.save(OUT / "CU10_caso_de_uso_UML.png", dpi=(180, 180))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    cu01()
    cu02()
    cu03()
    cu04()
    cu05()
    cu06()
    cu07()
    cu08()
    cu09()
    cu10()
