import pytest

from erpnext_dte_sv.reglas import copia_configuracion as r
from erpnext_dte_sv.reglas.ambiente import Sitio


def test_pasan_los_productos_solo_si_se_piden():
	sin = r.permitidos({"Tributo MH"}, con_productos=False)
	assert {"Company", "Role", "Emisor DTE", "Tributo MH"} <= sin
	assert r.permitidos({"Tributo MH"}, con_productos=True) - sin == {"Item", "Item Price", "Product Bundle"}


@pytest.mark.parametrize(
	"doctype",
	"Customer|Supplier|Contact|Address|User|Employee|Sales Person|Sales Invoice|DTE|Correlativo DTE|Bitacora DTE|"
	"Email Account|Bank Account|Server Script|Webhook|Notification|Auto Email Report|Email Queue|File|BOM".split(
		"|"
	),
)
def test_lo_que_lleva_datos_o_actua_solo_no_esta_en_la_lista(doctype):
	assert doctype not in r.permitidos((), con_productos=True)


def test_sitio_de_la_copia():
	de_pruebas = Sitio("Pruebas", de_pruebas=True)
	assert r.sitio_de_la_copia(Sitio("Pruebas", usado=True)) == Sitio()
	assert r.sitio_de_la_copia(de_pruebas) == Sitio()
	for origen in (Sitio("Producción", usado=True), Sitio(mezclado=True), Sitio()):
		assert r.sitio_de_la_copia(origen) == de_pruebas


@pytest.mark.parametrize(
	("campo", "tipo", "esperado"),
	[
		("dte_nit", "Data", True),
		("impersonate", "Check", True),
		("branch", "Link", True),
		("custom_contacto", "Data", False),
		("custom_salario", "Currency", False),
		("custom_empleados", "Table", False),
	],
)
def test_campos_agregados(campo, tipo, esperado):
	assert r.agregado_que_pasa(campo, tipo) is esperado


@pytest.mark.parametrize(
	("doctype", "fila", "esperado"),
	[
		("Item Price", {"customer": "C"}, True),
		("Pricing Rule", {"supplier": "P"}, True),
		("Tax Rule", {"customer": None, "supplier": ""}, False),
		("POS Profile", {"customer": "C"}, False),
		("Workspace", {"for_user": "a@b.sv"}, True),
		("Dock", {"user": "a@b.sv"}, True),
		("Scheduled Job Type", {"server_script": "S"}, True),
		("Scheduled Job Type", {"method": "m"}, False),
		("Report", {"server_script": "S"}, False),
		("Flow Tool", {"is_system_generated": 0}, True),
		("Flow Tool", {"is_system_generated": 1}, False),
		("Flow Skill", {"is_system_generated": 0}, True),
	],
)
def test_filas_que_no_pasan(doctype, fila, esperado):
	assert r.no_pasa(doctype, fila) is esperado


@pytest.mark.parametrize(
	("fila", "esperado"),
	[
		({"custom": 0}, True),
		({"custom": 1}, False),
		({"standard": "Yes"}, True),
		({"standard": "No"}, False),
		({"is_standard": 1}, True),
		({"is_system_generated": 1}, True),
		({"is_system_generated": 0}, False),
		({}, False),
	],
)
def test_de_fabrica(fila, esperado):
	assert r.de_fabrica(fila) is esperado


@pytest.mark.parametrize(
	("texto", "esperado"),
	[
		("llamar a Marta al 7000-0000", ["un teléfono"]),
		("llamar al +503 2222 0000", ["un teléfono"]),
		("pedido 9000-0000 o 170000000", []),
		("Escribir a MARTA@Ejemplo.COM.SV", ["un correo"]),
		("DUI 01234567-8", ["un DUI"]),
		("NIT 0614-010190-101-1", ["un NIT"]),
		("NIT 06140101901011", ["un NIT"]),
		("Clave: abcd", ["una contraseña"]),
		('{"api_key": "abcd"}', ["una contraseña"]),
		("la contraseña es gato1", ["una contraseña"]),
		("Authorization: Bearer abc.def-ghi", ["una contraseña"]),
		("usar A1" + "b" * 30, ["una contraseña"]),
		("usar " + "b" * 40, []),
		("Cambie su clave cada mes", []),
		("<img src='DATA:image/png;base64,A1" + "b" * 60 + "'>", []),
		("clave: data:image/png;base64,AAAA", []),
		("Pago a 30 días", []),
		("marta@ejemplo.sv, 7000-0000", ["un correo", "un teléfono"]),
	],
)
def test_parece(texto, esperado):
	assert r.parece(texto) == esperado


def test_linea():
	assert r.linea("Nota", "<p>Pago a\n 30\x1b días</p>") == "Nota: «Pago a 30 días»"
	assert r.linea("Nota", "a" * 100) == f"Nota: «{'a' * 100}»"
	assert r.linea("Nota", "a" * 101) == f"Nota: «{'a' * 100}…»"
	assert r.linea("Nota", "a@b.sv 7000-0000") == (
		"Nota: «a@b.sv 7000-0000» Parece contener un correo, un teléfono."
	)
	assert r.linea("Nota", "a@b.sv clave: abcd") == (
		"Nota: parece contener un correo, una contraseña. No se muestra."
	)


def test_mensaje():
	assert r.SOLO_MARIADB == "DTE-COPIA-01: La copia sin datos solo se puede hacer en un sitio con MariaDB."
