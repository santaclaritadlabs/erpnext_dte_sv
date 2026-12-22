import pytest

from erpnext_dte_sv.reglas import formatos as f


@pytest.mark.parametrize("nit", ["0614-010190-101-1", "06140101901011", "012345678", "01234567-8"])
def test_nit_valido(nit):
	assert f.error_nit(nit) is None


@pytest.mark.parametrize(
	"nit",
	[
		"0614-010190-101",
		"0614010190101",
		"06140101901011X",
		"",
		"-06140101901011",
		"0614--010190-101-1",
		"0123456789",
		"00000000٣",
	],
)
def test_nit_invalido(nit):
	assert f.error_nit(nit) == f.MSG_NIT


@pytest.mark.parametrize("dui", ["01234567-8", "012345678"])
def test_dui_valido(dui):
	assert f.error_dui(dui) is None


@pytest.mark.parametrize("dui", ["01234567", "0123456789", "0614-010190-101-1", "01234567-X", "00000000٣"])
def test_dui_invalido(dui):
	assert f.error_dui(dui) == f.MSG_DUI


@pytest.mark.parametrize("nrc", ["123456-7", "1234567", "12", "1-2", "1234567-8", "12345678"])
def test_nrc_valido(nrc):
	assert f.error_nrc(nrc) is None


@pytest.mark.parametrize("nrc", ["1", "123456789", "1234567-89", "12-34-5", "12a", "-12", "12345678-9", "0٣"])
def test_nrc_invalido(nrc):
	assert f.error_nrc(nrc) == f.MSG_NRC


def test_vacios_no_son_error():
	assert f.error_nrc("") is None
	assert f.error_nrc(None) is None
	assert f.error_documento_identificacion(None, "123") is None
	assert f.error_documento_identificacion("36", "") is None


def test_nit_de_emisor():
	assert f.error_nit_de_emisor("123", True) == f.MSG_NIT
	assert f.error_nit_de_emisor("123", False) is None
	assert f.error_nit_de_emisor("", True) is None
	assert f.error_nit_de_emisor("0614-010190-101-1", True) is None


def test_documento_identificacion_segun_tipo():
	assert f.error_documento_identificacion("36", "0614-010190-101-1") is None
	assert f.error_documento_identificacion("36", "012345678") is None
	assert f.error_documento_identificacion("36", "123") == f.MSG_NIT
	assert f.error_documento_identificacion("13", "01234567-8") is None
	assert f.error_documento_identificacion("13", "0614-010190-101-1") == f.MSG_DUI
	assert f.error_documento_identificacion("03", "A" * 20) is None
	assert f.error_documento_identificacion("03", "A" * 21) == f.MSG_OTRO_DOCUMENTO


@pytest.mark.parametrize(
	"persona,nrc,en_el_salvador,tipo",
	[
		(f.PERSONA_NATURAL, None, True, "13"),
		(f.PERSONA_NATURAL, "1234567", True, "36"),
		(f.PERSONA_JURIDICA, None, True, "36"),
		(f.PERSONA_JURIDICA, "1234567", True, "36"),
		(f.PERSONA_NATURAL, None, False, None),
		(f.PERSONA_JURIDICA, "1234567", False, None),
	],
)
def test_tipo_de_documento_que_espera_el_mh(persona, nrc, en_el_salvador, tipo):
	assert f.tipo_de_documento(persona, nrc, en_el_salvador=en_el_salvador) == tipo


def aviso_de_tipo(tipo, persona=f.PERSONA_NATURAL, nrc=None, en_el_salvador=True):
	return f.aviso_tipo_de_documento(
		{
			"nombre": "Ana",
			"tipo_de_persona": persona,
			"nrc": nrc,
			"en_el_salvador": en_el_salvador,
			"tipo": tipo,
		}
	)


def test_aviso_si_el_tipo_de_documento_no_es_el_que_espera_el_mh():
	assert aviso_de_tipo("36") == (
		"Ana es persona natural sin NRC: el MH espera DUI, no NIT (Normativa, Anexo II, campo 38). Puede guardar igual."
	)
	assert "natural con NRC: el MH espera NIT, no DUI" in aviso_de_tipo("13", nrc="1-2")
	assert "jurídica: el MH espera NIT, no DUI" in aviso_de_tipo("13", f.PERSONA_JURIDICA)
	assert "jurídica: el MH espera NIT, no otro documento" in aviso_de_tipo("03", f.PERSONA_JURIDICA)
	assert aviso_de_tipo("13") is None
	assert aviso_de_tipo("36", nrc="1-2") is None
	assert aviso_de_tipo(None) is None
	assert aviso_de_tipo("36", en_el_salvador=False) is None
	for extranjero in ("02", "03", "37"):
		assert aviso_de_tipo(extranjero) is None
		assert aviso_de_tipo(extranjero, nrc="1-2") is None


def test_error_tipo_de_persona():
	assert f.error_tipo_de_persona("Customer", "Partnership") == (
		"El tipo de cliente debe ser Persona natural o Persona jurídica."
	)
	assert f.error_tipo_de_persona("Supplier", "Otro") == (
		"El tipo de proveedor debe ser Persona natural o Persona jurídica."
	)
	for bueno in ("Company", "Individual", None, ""):
		assert f.error_tipo_de_persona("Supplier", bueno) is None


def test_tras_un_cambio_solo_se_sigue_la_propuesta_si_nadie_eligio_otro_valor():
	def cambio(actual, guardado, antes):
		return f.tras_un_cambio(actual, guardado=guardado, propuesto_antes=antes, propuesto="36")

	assert cambio("13", "13", "13") == "36"
	assert cambio("03", "13", "13") == "03"  # lo cambia en este guardado
	assert cambio("13", "03", "13") == "13"  # venía de otro que había elegido
	assert cambio("03", "03", "13") == "03"  # lo había elegido antes


def test_solo_digitos():
	assert f.solo_digitos("0-1٣") == "01"
	assert f.solo_digitos("0614-010190-101-1") == "06140101901011"
	assert f.solo_digitos(None) == ""


@pytest.mark.parametrize("codigo", ["M001", "S123", "B999", "P000"])
def test_codigo_establecimiento_valido(codigo):
	assert f.error_codigo_establecimiento(codigo) is None


@pytest.mark.parametrize("codigo", ["X001", "M01", "M0001", "m001", "MA01", "", "B00٣"])
def test_codigo_establecimiento_invalido(codigo):
	assert f.error_codigo_establecimiento(codigo) == f.MSG_ESTABLECIMIENTO


def test_codigo_punto_de_venta():
	assert f.error_codigo_punto_venta("P00٣") == f.MSG_PUNTO_VENTA
	assert f.error_codigo_punto_venta("P001") is None
	for malo in ("M001", "P01", "P0001", "p001"):
		assert f.error_codigo_punto_venta(malo) == f.MSG_PUNTO_VENTA
