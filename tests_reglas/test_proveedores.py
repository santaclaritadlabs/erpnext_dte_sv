import pytest

from erpnext_dte_sv.reglas import proveedores as p


@pytest.mark.parametrize(
	("persona", "nrc", "domiciliado", "excluido"),
	[
		("Individual", None, 1, True),
		("Individual", "123456-7", 1, False),
		("Individual", None, 0, False),
		("Company", None, 1, False),
	],
)
def test_excluido_propuesto(persona, nrc, domiciliado, excluido):
	assert p.excluido_propuesto(persona, nrc, domiciliado=domiciliado) is excluido


def test_pregunta_domicilio():
	assert p.pregunta_domicilio("Juan Pérez") == (
		"¿Juan Pérez está domiciliado en El Salvador para impuestos? Lo está si vive aquí más de 200 días seguidos en el "
		"año o si tiene aquí su negocio principal (Código Tributario, art. 53). Quien vino unos días y dio la dirección de "
		"su hotel no lo está."
	)


def test_aviso_sin_domicilio():
	assert p.aviso_sin_domicilio("Acme", "Canadá") == (
		"Acme quedó sin «Domiciliado en El Salvador para impuestos», porque su dirección principal es de Canadá. Si está "
		"domiciliado aquí, márquela de nuevo en su ficha."
	)
