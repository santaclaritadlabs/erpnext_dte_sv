import pytest

from erpnext_dte_sv.reglas import clientes
from erpnext_dte_sv.reglas import documento as rd


def test_documento_comparable():
	assert clientes.documento_comparable("36", "0614-010190-101-3") == "06140101901013"
	assert clientes.documento_comparable("13", "01234567-8") == "012345678"
	assert clientes.documento_comparable("03", " ab-12 3 ") == "AB-123"
	assert clientes.documento_comparable("37", "12-3") == "12-3"
	# Un cliente anterior al conector no tiene tipo: su NIT se compara igual.
	assert clientes.documento_comparable(None, "0614-010190-101-3") == "06140101901013"
	assert clientes.documento_comparable(None, "A-1") == "A-1"
	assert clientes.documento_comparable(None, None) == ""


def test_aviso_duplicado():
	assert clientes.aviso_duplicado("36", "06140101901013", []) is None
	assert clientes.aviso_duplicado("36", "06140101901013", [("Distribuidora El Sol", 0)]) == (
		"DTE-CLIENTE-01: El NIT 06140101901013 ya lo tiene el cliente Distribuidora El Sol. Revisa si es el mismo cliente "
		"antes de facturarle con dos registros."
	)
	assert clientes.aviso_duplicado("03", "P1", [("Ana", 0), ("Beto", 1), ("Caro", 0)]) == (
		"DTE-CLIENTE-01: El número de documento P1 ya lo tienen los clientes Ana, Beto (deshabilitado) y Caro. Revisa si es "
		"el mismo cliente antes de facturarle con varios registros."
	)
	assert clientes.aviso_duplicado("13", "1", [("Ana", 1)]).startswith(
		"DTE-CLIENTE-01: El DUI 1 ya lo tiene el cliente Ana (deshabilitado). "
	)


def test_aviso_revisar_retencion():
	assert clientes.ASUNTO_REVISAR_RETENCION == "Revisa los clientes que retienen el 1 % de IVA"
	assert clientes.aviso_revisar_retencion(["Ana", "Alcaldía"]) == (
		"El cliente ahora tiene dos casillas: «Gran contribuyente» y «Agente de retención designado por el MH». Estos "
		"clientes tenían marcada «Agente de retención de IVA (1 %)» y quedaron como gran contribuyente. Si alguno es un "
		"agente designado por el MH, como una alcaldía, un ministerio o una institución autónoma, cambia sus casillas: "
		"Ana, Alcaldía."
	)


@pytest.mark.parametrize(
	("emisor", "gran_contribuyente", "designado", "retiene"),
	[
		(0, 1, 0, True),
		(0, 0, 0, False),
		(1, 1, 0, False),
		(1, 0, 0, False),
		(0, 0, 1, True),
		(1, 0, 1, True),
		(1, 1, 1, True),
	],
)
def test_quien_retiene(emisor, gran_contribuyente, designado, retiene):
	assert (
		rd.comprador_retiene(
			vendedor_gran_contribuyente=emisor,
			gran_contribuyente=gran_contribuyente,
			agente_designado=designado,
		)
		is retiene
	)


def test_esta_en_el_salvador():
	assert clientes.esta_en_el_salvador("El Salvador") and clientes.esta_en_el_salvador(None)
	assert not clientes.esta_en_el_salvador("Guatemala")
