"""Venta por cuenta de terceros (ESP-014): de quién es una venta, sus mensajes y la sección ventaTercero de cada tipo."""

import pytest

from erpnext_dte_sv.reglas import documento as rd
from erpnext_dte_sv.reglas import representacion as rg
from erpnext_dte_sv.reglas import respuesta, tercero, validacion
from tests_reglas.test_bitacora_archivo_representacion import nombres
from tests_reglas.test_ccf import documento_ccf, receptor
from tests_reglas.test_fe import doc, l
from tests_reglas.test_fex import CATALOGOS, documento_fex
from tests_reglas.test_notas import nota
from tests_reglas.test_notas import original as credito_fiscal
from tests_reglas.test_retorno import er
from tests_reglas.test_retorno import original as factura


def item(nombre, mandante=None, nombre_mandante=None):
	return {"nombre": nombre, "mandante": mandante, "nombre_mandante": nombre_mandante}


LIBRO = item("Cien años de soledad", "CLI-1", "Editorial Cuscatlán")
OTRO_LIBRO = item("Pedro Páramo", "CLI-1", "Editorial Cuscatlán")
CUADERNO = item("Cuaderno")
EDITORIAL = receptor(nombre="Editorial Cuscatlán, S.A. de C.V.")
SECCION = {"nit": "06140101901013", "nombre": "Editorial Cuscatlán, S.A. de C.V.", "codDomiciliado": 1}


def test_mandante_de_la_venta():
	assert tercero.mandante([LIBRO, OTRO_LIBRO]) == "CLI-1"
	assert tercero.mandante([CUADERNO, CUADERNO]) is None
	assert tercero.mandante([LIBRO, CUADERNO]) is None
	assert tercero.mandante([]) is None


def test_no_se_mezclan_ventas_propias_y_de_un_mandante():
	assert tercero.error_mezcla([]) is None
	assert tercero.error_mezcla([CUADERNO, CUADERNO]) is None
	assert tercero.error_mezcla([LIBRO, OTRO_LIBRO]) is None
	assert tercero.error_mezcla([LIBRO, CUADERNO, OTRO_LIBRO, LIBRO]) == (
		"DTE-TER-01: Esta venta mezcla ítems de distintos dueños: Cien años de soledad, Pedro Páramo (de Editorial "
		"Cuscatlán) y Cuaderno (venta propia). El MH no acepta en un mismo documento ventas propias y ventas por cuenta de un "
		"mandante, ni ventas de dos mandantes. Haz un documento para cada uno."
	)


def test_no_se_mezclan_dos_mandantes_aunque_se_llamen_igual():
	otro = item("Rayuela", "CLI-2", "Editorial Cuscatlán")
	assert "Cien años de soledad (de Editorial Cuscatlán) y Rayuela (de Editorial Cuscatlán)." in (
		tercero.error_mezcla([LIBRO, otro])
	)


def test_datos_del_mandante():
	assert tercero.error_datos("Editorial", EDITORIAL) is None
	assert tercero.error_datos("Editorial", receptor(nrc=None)) == (
		"DTE-TER-02: Esta venta es por cuenta de Editorial y falta su NRC. Llénalo en el cliente, sección Facturación "
		"electrónica (MH)."
	)
	assert tercero.error_datos("Editorial", receptor(numero=None, cod_actividad=None, direccion=None)) == (
		"DTE-TER-02: Esta venta es por cuenta de Editorial y faltan su NIT, su actividad económica y su dirección con "
		"distrito. Llénalos en el cliente y en su dirección principal, sección Facturación electrónica (MH)."
	)
	assert "y faltan su NIT y su NRC. Llénalos en el cliente, sección" in (
		tercero.error_datos("Editorial", receptor(numero=None, nrc=None))
	)
	assert "falta su nombre." in tercero.error_datos("Editorial", receptor(nombre=""))


def test_datos_del_mandante_de_una_liquidacion():
	error = tercero.error_datos("Editorial", receptor(nrc=None), "liquidación")
	assert error.startswith("DTE-TER-02: Esta liquidación es por cuenta de Editorial y falta ")


def test_solo_mandantes_de_el_salvador():
	assert tercero.error_fuera_del_pais("Editorial Andina", None, es_mandante=True) is None
	assert tercero.error_fuera_del_pais("Editorial Andina", "El Salvador", es_mandante=True) is None
	assert tercero.error_fuera_del_pais("Editorial Andina", "Colombia", es_mandante=False) is None
	assert tercero.error_fuera_del_pais("Editorial Andina", "Colombia", es_mandante=True) == (
		"DTE-TER-03: Editorial Andina está marcado como «Mandante (vendemos por su cuenta)» y su dirección principal es de "
		"Colombia. El conector solo acepta mandantes de El Salvador, porque el comprobante de liquidación lleva una dirección "
		"del país. Quita la marca o corrige la dirección."
	)


def test_solo_se_vende_por_cuenta_de_un_mandante():
	assert tercero.error_no_es_mandante("Editorial", es_mandante=1) is None
	assert tercero.error_no_es_mandante("Editorial", es_mandante=0) == (
		"Editorial no está marcado como «Mandante (vendemos por su cuenta)». Marca la casilla en el cliente o elige otro en "
		"«Se vende por cuenta de»."
	)


def test_seccion():
	assert tercero.armar(EDITORIAL) == SECCION


@pytest.mark.parametrize("armar", [lambda **kw: doc([l(113)], **kw), documento_ccf, documento_fex])
def test_una_venta_lleva_a_su_mandante(armar):
	d = armar(tercero=SECCION)
	assert d["ventaTercero"] == SECCION
	assert validacion.revisar(rd.compacto(d), CATALOGOS) == []
	assert armar()["ventaTercero"] is None


def test_una_nota_y_un_retorno_repiten_el_mandante_de_su_original():
	assert nota(original=credito_fiscal(tercero=SECCION))["ventaTercero"] == SECCION
	assert er(original=factura(tercero=SECCION))["ventaTercero"] == SECCION
	assert nota()["ventaTercero"] is er()["ventaTercero"] is None


def test_representacion_grafica():
	con_mandante = respuesta.archivo_dte(rd._a_json(doc([l(113)], tercero=SECCION)), "a.b.c", "SELLO")
	assert rg.modelo(con_mandante, nombres)["tercero"] == SECCION
