"""Reglas del proveedor (Supplier): su domicilio para impuestos y si es sujeto excluido del IVA (ESP-012)."""

from erpnext_dte_sv.reglas.configuracion import RETENCION, SUJETO_EXCLUIDO
from erpnext_dte_sv.reglas.formatos import PERSONA_NATURAL


def excluido_propuesto(tipo_de_persona, nrc, *, domiciliado):
	"""Si se propone «Sujeto excluido del IVA»: una persona natural domiciliada en El Salvador y sin NRC, de cualquier
	nacionalidad (LIVA art. 28; CT art. 119 c)."""
	return bool(domiciliado) and tipo_de_persona == PERSONA_NATURAL and not nrc


def tipos_de_la_compra(*, domiciliado, sujeto_excluido, con_retencion):
	"""Los tipos de DTE que da una compra a este proveedor: la factura de sujeto excluido, nunca a quien vende desde el
	exterior (CT art. 161), o el comprobante de la retención que la empresa le hace a quien sí está inscrito."""
	if domiciliado and sujeto_excluido:
		return (SUJETO_EXCLUIDO,)
	return (RETENCION,) if con_retencion else ()


def aviso_sin_domicilio(nombre, pais):
	"""Se guardó una dirección principal de otro país y la casilla del domicilio se quitó sola."""
	return (
		f"{nombre} quedó sin «Domiciliado en El Salvador para impuestos», porque su dirección principal es de {pais}. Si está "
		"domiciliado aquí, márquela de nuevo en su ficha."
	)


def pregunta_domicilio(nombre):
	"""Lo que se pregunta al guardar un proveedor que se identifica con pasaporte."""
	return (
		f"¿{nombre} está domiciliado en El Salvador para impuestos? Lo está si vive aquí más de 200 días seguidos en el año "
		"o si tiene aquí su negocio principal (Código Tributario, art. 53). Quien vino unos días y dio la dirección de su "
		"hotel no lo está."
	)
