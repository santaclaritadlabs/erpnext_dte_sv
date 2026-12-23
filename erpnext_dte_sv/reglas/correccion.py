"""«Corregir NRE» (ESP-013): qué se puede corregir en la nota de remisión de una entrega sin cancelar la entrega."""

from erpnext_dte_sv.reglas import estados, factura

NRE_10 = "DTE-NRE-10"
MARCA = "dte_devolucion_de_correccion"  # el campo de la devolución que crea «Corregir NRE»
DEVOLUCION_REPUESTA = "La nota vigente ya dice estas cantidades: solo se hizo la devolución por la diferencia y no sale otra nota."
SOLO_ENTREGAS = "«Corregir NRE» es solo para la nota de remisión con sello de una nota de entrega."
SIN_CAMBIOS = (
	f"{NRE_10}: La nota corregida quedaría igual a la que tiene sello. Cambia una cantidad, el transporte, el título o la dirección, o "
	"corrige antes el dato en el cliente."
)
SIN_LINEAS = f"{NRE_10}: La nota corregida queda sin bienes. Si la entrega no se hizo, usa «Invalidar DTE» con el motivo 2."
DIRECCION_AJENA = f"{NRE_10}: La dirección de entrega no es del cliente. Elige una de sus direcciones."
TITULO_AJENO = f"{NRE_10}: Una nota de entrega solo va a título de «Propiedad» u «Otros»."


def error_de_cantidades(lineas):
	"""lineas: las de la entrega, con articulo, antes (lo que dice la nota), ahora y entera (si sale o se queda completa, porque lleva
	lotes o series)."""
	for l in lineas:
		if not 0 <= l["ahora"] <= l["antes"]:
			return (
				f"{NRE_10}: {l['articulo']}: la cantidad solo puede bajar, de {numero(l['antes'])} hasta 0. Lo que salió de más va en "
				"otra nota de entrega, con su propia nota de remisión."
			)
		if l["entera"] and l["ahora"] not in (0, l["antes"]):
			return (
				f"{NRE_10}: {l['articulo']} lleva lotes o números de serie, y el conector no sabe cuáles no salieron. Pon 0 para quitar "
				"la línea y haz una nota de entrega nueva con los correctos."
			)
	return None if any(l["ahora"] for l in lineas) else SIN_LINEAS


def numero(cantidad):
	return f"{cantidad:g}"


def cobrado_de_mas(lineas):
	"""[(factura, artículo, cobrado, ahora)] de lo que hay que avisar. lineas: articulo, entregado, ahora y cobrado, {factura: cantidad}. Una
	factura anterior a la entrega que cobró más que ella tiene bienes en otras entregas: no se sabe si sobra."""
	return [
		(factura, l["articulo"], cobrado, l["ahora"])
		for l in lineas
		for factura, cobrado in l["cobrado"].items()
		if l["ahora"] < cobrado <= l["entregado"]
	]


def msg_cobrado_de_mas(factura, articulo, cobrado, ahora):
	return (
		f"La factura {factura} cobró {numero(cobrado)} de {articulo} y la nota de remisión corregida dice {numero(ahora)}. Si la "
		"diferencia se entregará después, la factura está bien. Si el cliente no la quiere, corrige la factura."
	)


def msg_rechazada(nombre, entrega, motivo, hasta):
	"""DTE-TX-02 de la nota corregida: la anterior sigue válida."""
	return (
		f"DTE-TX-02: El MH rechazó la nota de remisión corregida {nombre} de la entrega {entrega}. Motivo: {motivo}<br>La nota anterior "
		"sigue válida. Corrige el dato y usa otra vez «Corregir NRE» en la entrega antes del "
		f"{hasta:%d/%m/%Y %H:%M}, para conservar el mismo código."
	)


# --- Si la corrección no llega a invalidar la nota anterior ---


NUEVA_DESCARTADA = "Descartada: ya no se puede corregir con el mismo código."


def no_saldra(estado, motivo_espera=None):
	"""Si la nota nueva ya no puede tener sello sin otra corrección: el MH la rechazó o su fecha salió de la tolerancia."""
	return estado == estados.RECHAZADO or (
		(estado, motivo_espera) == (estados.PENDIENTE, factura.FUERA_DE_TOLERANCIA)
	)


def msg_fuera_de_tolerancia(emision, entrega):
	return (
		f"{factura.FUERA_DE_TOLERANCIA}: La nota de remisión corregida de la entrega {entrega} es del {emision:%d/%m/%Y %H:%M} y ya no se "
		"puede transmitir con esa fecha (el MH acepta hasta un día de diferencia). Usa otra vez «Corregir NRE» en la entrega: sale con "
		"la fecha de hoy."
	)


def se_descarta(estado, motivo_espera=None):
	"""Si la invalidación de la nota anterior se puede descartar: con la nueva en camino o con sello quedarían dos por la misma
	entrega."""
	return estado in (None, estados.DESCARTADO) or no_saldra(estado, motivo_espera)


NO_SE_DESCARTA = (
	"La nota de remisión corregida ya va en camino o tiene sello. Si se descarta la invalidación de la anterior, la entrega queda con "
	"dos notas."
)


def que_hacer_si_se_descarta(entrega, anterior, nueva, *, dos_notas):
	if not dos_notas:
		return (
			f"La nota de remisión {anterior} sigue vigente. Si falta corregirla, usa otra vez «Corregir NRE» en la entrega {entrega}; la "
			"devolución por la diferencia, si la hubo, se conserva."
		)
	return (
		f"La entrega {entrega} queda con dos notas de remisión: {anterior} y la corregida {nueva}. Invalida la {nueva} para que quede "
		"una sola."
	)


def msg_devolucion_cancelada(entrega):
	return (
		f"La nota de remisión de la entrega {entrega} se corrigió con las cantidades que descuenta esta devolución. Sin ella, la entrega "
		"y su nota ya no dicen lo mismo. Usa «Corregir NRE» en la entrega: con las cantidades de la nota se repone la devolución, y con "
		"otras sale una nota nueva."
	)
