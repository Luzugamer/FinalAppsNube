"""Genera el diagrama de componentes de la presentación."""

from pathlib import Path
from math import atan2, cos, sin, pi

from PIL import Image, ImageDraw, ImageFont


ANCHO, ALTO = 2400, 1450
NEGRO = "#111111"
BLANCO = "#ffffff"
SALIDA = Path(__file__).with_name("componentes_comunicacion_actualizado.png")
FUENTE = "C:/Windows/Fonts/arial.ttf"
FUENTE_NEGRITA = "C:/Windows/Fonts/arialbd.ttf"

imagen = Image.new("RGB", (ANCHO, ALTO), BLANCO)
d = ImageDraw.Draw(imagen)


def fuente(tamano, negrita=False):
    return ImageFont.truetype(FUENTE_NEGRITA if negrita else FUENTE, tamano)


def texto_centrado(texto, cx, cy, tamano, negrita=False):
    f = fuente(tamano, negrita)
    caja = d.textbbox((0, 0), texto, font=f)
    d.text((cx - (caja[2] - caja[0]) / 2, cy - (caja[3] - caja[1]) / 2 - caja[1]), texto, font=f, fill=NEGRO)


def panel(caja, titulo):
    d.rounded_rectangle(caja, radius=15, fill=BLANCO, outline=NEGRO, width=3)
    x1, y1, x2, _ = caja
    texto_centrado(titulo, (x1 + x2) / 2, y1 + 39, 32, True)
    d.line([(x1 + 20, y1 + 78), (x2 - 20, y1 + 78)], fill=NEGRO, width=2)


def nodo(caja, lineas):
    x1, y1, x2, y2 = caja
    d.rounded_rectangle(caja, radius=12, fill=BLANCO, outline=NEGRO, width=4)
    separacion = 9
    dimensiones = []
    for contenido, tamano, negrita in lineas:
        while True:
            f = fuente(tamano, negrita)
            b = d.textbbox((0, 0), contenido, font=f)
            ancho, alto = b[2] - b[0], b[3] - b[1]
            if ancho <= x2 - x1 - 26:
                break
            tamano -= 1
            if tamano < 22:
                raise ValueError(f"El texto no cabe en el cuadro: {contenido}")
        dimensiones.append((contenido, tamano, negrita, alto))
    alto_total = sum(i[3] for i in dimensiones) + separacion * (len(dimensiones) - 1)
    if alto_total > y2 - y1 - 22:
        raise ValueError(f"Las líneas no caben en el cuadro: {lineas}")
    cursor = (y1 + y2 - alto_total) / 2
    for contenido, tamano, negrita, alto in dimensiones:
        texto_centrado(contenido, (x1 + x2) / 2, cursor + alto / 2, tamano, negrita)
        cursor += alto + separacion


def flecha(puntos, doble=False):
    d.line(puntos, fill=NEGRO, width=5, joint="curve")
    def punta(a, b):
        angulo = atan2(b[1] - a[1], b[0] - a[0])
        largo, apertura = 19, pi / 7
        lados = [
            (b[0] - largo * cos(angulo - apertura), b[1] - largo * sin(angulo - apertura)),
            (b[0] - largo * cos(angulo + apertura), b[1] - largo * sin(angulo + apertura)),
        ]
        d.polygon([b, *lados], fill=NEGRO)
    punta(puntos[-2], puntos[-1])
    if doble:
        punta(puntos[1], puntos[0])


def etiqueta(texto, cx, cy, tamano=26):
    f = fuente(tamano)
    b = d.textbbox((0, 0), texto, font=f)
    w, h = b[2] - b[0], b[3] - b[1]
    d.rectangle((cx - w / 2 - 8, cy - h / 2 - 7, cx + w / 2 + 8, cy + h / 2 + 7), fill=BLANCO)
    texto_centrado(texto, cx, cy, tamano)


texto_centrado("Componentes y comunicación del sistema", 1200, 72, 61, True)
texto_centrado("Sistema de gestión de servicio técnico", 1200, 135, 34)

panel((55, 210, 600, 1390), "CAPA DE PRESENTACIÓN")
panel((640, 210, 2350, 1390), "VM DE AWS · DOCKER COMPOSE")
panel((1090, 305, 1760, 1370), "CAPA DE APLICACIÓN")
panel((1820, 305, 2310, 1370), "DATOS Y RECURSOS")

# Conexiones dibujadas primero para que terminen limpiamente en los cuadros.
flecha([(330, 440), (330, 530)])
flecha([(700, 385), (650, 385), (650, 565), (550, 565)])
flecha([(550, 650), (1140, 650)], doble=True)
flecha([(330, 710), (330, 800)])
flecha([(550, 1110), (1055, 1110), (1055, 1320), (1580, 1320), (1580, 1270)])
flecha([(1425, 700), (1425, 740)])
flecha([(1425, 860), (1425, 920)])
flecha([(1265, 1060), (1265, 1140)])
flecha([(1580, 1060), (1580, 1140)])
flecha([(1710, 645), (1870, 645)])
flecha([(1710, 990), (1870, 990)])
flecha([(1710, 1205), (1870, 1205)])

nodo((105, 320, 550, 440), [
    ("Personal del negocio", 42, True),
    ("Superadmin · Admin · Técnico · Vendedor", 27, False),
])
nodo((105, 530, 550, 710), [
    ("Navegador", 47, True),
    ("React · Axios", 38, False),
    ("QR generado localmente", 32, False),
])
nodo((105, 800, 550, 920), [
    ("Imágenes externas", 38, True),
    ("de la pantalla de acceso", 31, False),
])
nodo((105, 1030, 550, 1190), [
    ("Teléfono", 44, True),
    ("captura de fotografía", 36, False),
    ("con token temporal", 32, False),
])
nodo((700, 325, 1030, 445), [
    ("Frontend (Vite)", 38, True),
    ("entrega la interfaz", 30, False),
])
nodo((1140, 580, 1710, 700), [
    ("API FastAPI", 44, True),
    ("HTTP · validación Pydantic", 32, False),
])
nodo((1140, 740, 1710, 860), [
    ("Identidad y acceso", 39, True),
    ("JWT · permisos · ámbito de empresa", 30, False),
])
nodo((1140, 920, 1710, 1060), [
    ("Módulos y reglas", 41, True),
    ("clientes · órdenes · inventario", 30, False),
    ("pagos · comprobantes · licencias", 30, False),
])
nodo((1140, 1140, 1390, 1270), [
    ("Comprobantes", 28, True),
    ("PDF · ReportLab", 28, False),
])
nodo((1450, 1140, 1710, 1270), [
    ("Captura QR", 32, True),
    ("sesión temporal", 27, False),
    ("un solo uso", 27, False),
])
nodo((1870, 570, 2260, 720), [
    ("Memoria", 39, True),
    ("sesiones QR", 31, False),
    ("caducan en 10 min", 29, False),
])
nodo((1870, 900, 2260, 1080), [
    ("PostgreSQL", 39, True),
    ("acceso con SQLAlchemy", 29, False),
    ("tablas compartidas", 29, False),
    ("empresa_id · FK compuestas", 25, False),
])
nodo((1870, 1130, 2260, 1280), [
    ("Disco local", 39, True),
    ("fotografías /static", 30, False),
    ("URL pública", 30, False),
])

etiqueta("entrega SPA", 770, 475, 25)
etiqueta("JSON + JWT · respuesta / PDF", 860, 605, 26)
etiqueta("carga imágenes", 435, 755, 24)
etiqueta("foto + token de captura", 800, 1065, 24)
imagen.save(SALIDA, optimize=True, dpi=(300, 300))
print(SALIDA)
