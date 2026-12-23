"""ESP-013: qué transferencia de material da una nota de remisión y dónde está cada almacén."""

from erpnext_dte_sv.reglas import traslados as rt

SOYAPANGO, SANTA_ANA = rt.lugar("M001", None, None), rt.lugar("M002", None, None)
LIBRERIA = rt.lugar(None, "Librería X", "Consignación")
FRIGORIFICO = rt.lugar(None, "Frigorífico Y", "Depósito")


def error(*lugares):
	return rt.error([("A", o, "B", d) for o, d in lugares])


def test_que_transferencia_da_una_nota():
	casos = [
		(SOYAPANGO, SANTA_ANA, ("M001", SANTA_ANA, "04")),
		(SOYAPANGO, LIBRERIA, ("M001", LIBRERIA, "03")),
		(SANTA_ANA, FRIGORIFICO, ("M002", FRIGORIFICO, "01")),
		(SOYAPANGO, SOYAPANGO, None),
		(LIBRERIA, SOYAPANGO, None),  # el regreso
		(LIBRERIA, LIBRERIA, None),
	]
	for origen, destino, esperado in casos:
		assert rt.envio([(origen, destino)]) == esperado
		assert error((origen, destino)) is None
	assert rt.envio([]) is None and rt.error([]) is None
	assert rt.envio([(SOYAPANGO, SANTA_ANA)] * 2).llega_a.establecimiento == "M002"


def test_con_un_solo_establecimiento_no_hace_falta_la_lista():
	assert rt.lugar(None, None, None, unico="M001") == SOYAPANGO
	assert rt.lugar("M002", None, None, unico="M001") == SANTA_ANA
	assert rt.lugar(None, "Librería X", "Consignación", unico="M001") == LIBRERIA


def test_un_almacen_sin_lugar():
	vacio = rt.Lugar()
	assert error((SOYAPANGO, vacio)) == (
		"DTE-NRE-05: El almacén «B» no está en ningún establecimiento, y el conector no sabe si esta transferencia necesita una nota de "
		"remisión. Un administrador DTE lo agrega en el Establecimiento DTE, campo «Almacenes de este establecimiento». Si está en el "
		"local de un cliente, llena «Cliente en consignación o depósito» en el almacén."
	)
	assert error((vacio, vacio), (vacio, SANTA_ANA)) == (
		"DTE-NRE-05: Los almacenes «A», «B» no están en ningún establecimiento, y el conector no sabe si esta transferencia necesita una "
		"nota de remisión. Un administrador DTE los agrega en el Establecimiento DTE, campo «Almacenes de este establecimiento». Si está "
		"en el local de un cliente, llena «Cliente en consignación o depósito» en el almacén."
	)


def test_entre_clientes_y_varios_envios():
	assert error((LIBRERIA, FRIGORIFICO)) == (
		"DTE-NRE-05: Los bienes no pasan del almacén de un cliente al de otro: una nota de remisión sale de un establecimiento de la "
		"empresa. Regrésalos a un almacén tuyo y envíalos desde ahí con otra transferencia."
	)
	for otra in (
		(SOYAPANGO, LIBRERIA),
		(SOYAPANGO, SOYAPANGO),
		(SANTA_ANA, SOYAPANGO),
		(LIBRERIA, SOYAPANGO),
	):
		assert error((SOYAPANGO, SANTA_ANA), otra) == (
			"DTE-NRE-09: Esta transferencia junta envíos distintos, y cada nota de remisión lleva un solo origen y un solo destino. Haz "
			"una transferencia por cada establecimiento o cliente al que van los bienes, y otra para lo que no sale del local."
		)


def test_el_almacen_de_un_cliente():
	def revisar(titulo, establecimiento=None):
		return rt.error_almacen_del_cliente("Librería X - FC", titulo=titulo, establecimiento=establecimiento)

	assert revisar("Consignación") is None and revisar("Depósito") is None
	assert revisar(None) == (
		"El almacén Librería X - FC tiene un cliente en consignación o depósito. Elige el título: Consignación o Depósito."
	)
	assert revisar("Depósito", "M001 · Soyapango") == (
		"El almacén Librería X - FC está en la lista del establecimiento M001 · Soyapango, y un almacén en el local de un cliente no es "
		"de un establecimiento. Quítalo de esa lista o quita el cliente."
	)


def test_el_almacen_de_un_establecimiento():
	bien = {"empresa": True, "grupo": 0, "cliente": None, "otro": None}
	casos = {
		"empresa": (False, "El almacén B es de otra empresa."),
		"grupo": (1, "El almacén B es un grupo. Agrega los almacenes que contiene."),
		"cliente": (
			"Librería X",
			"El almacén B está en el local del cliente Librería X: no es de un establecimiento de la empresa.",
		),
		"otro": ("M001 · Soyapango", "El almacén B ya está en el establecimiento M001 · Soyapango."),
	}
	assert rt.error_almacen_del_establecimiento("B", bien) is None
	for campo, (valor, texto) in casos.items():
		assert rt.error_almacen_del_establecimiento("B", {**bien, campo: valor}) == texto
