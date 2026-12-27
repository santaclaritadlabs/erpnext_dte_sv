import pytest

from erpnext_dte_sv.reglas import agentes
from erpnext_dte_sv.reglas.configuracion import DOCTYPES_DE_ORIGEN, ENTREGAS

GUARDAR, VALIDAR, CANCELAR = "before_validate", "before_submit", "before_cancel"
CAMBIAR, DIRECTO, RENOMBRAR = "before_update_after_submit", "before_change", "before_rename"
BORRAR = "on_trash"


def error(evento, doctype, **d):
	base = dict.fromkeys(
		(
			"sin_permisos",
			"validado",
			"en_caja",
			"proposito",
			"con_dte",
			"pagada",
			"es_devolucion",
			"ajeno",
			"publico",
			"cuenta_activa",
			"campos_directos",
			"revisada",
		)
	)
	base["cambios"] = ()
	return agentes.error(evento, {**base, "doctype": doctype, **d})


def test_textos_de_los_mensajes():
	assert agentes.PIDE_APROBACION == (
		"[DTE-AGENTE-01] Esto necesita el visto bueno de una persona. Pide la aprobación."
	)
	assert agentes.OTRO_CORREO == (
		"[DTE-AGENTE-02] Un agente solo puede reenviar el DTE al correo con que se emitió."
	)
	assert agentes.NO_PUEDE == "[DTE-AGENTE-03] Un agente no puede hacer esto. Pídelo a una persona."
	assert agentes.ROLES_QUE_NO_VAN_JUNTOS == (
		"[DTE-AGENTE-04] Un usuario con el rol Agente DTE no puede ser Administrator ni tener System Manager, "
		"Script Manager, Administrador DTE, Accounts Manager ni un rol que cambie precios."
	)
	assert agentes.VENTA_DE_CAJA == "[DTE-AGENTE-05] Un agente no puede hacer ventas de caja."
	assert (
		agentes.AUTOMATICO == "[DTE-AGENTE-06] Un agente no puede programar documentos ni envíos automáticos."
	)
	assert agentes.CORREO_SIN_ENVIAR == (
		"[DTE-AGENTE-07] Un agente no puede enviar correos desde ERPNext. Solo puede reenviar un DTE."
	)
	assert agentes.COMPRA_PAGADA == (
		"[DTE-AGENTE-08] Un agente no puede guardar una compra ya pagada. Guárdala sin el pago y pide el pago aparte."
	)


@pytest.mark.parametrize("doctype", sorted(agentes.SIN_APROBACION - {agentes.MOVIMIENTO}))
def test_lo_que_el_agente_hace_solo(doctype):
	for evento in (GUARDAR, VALIDAR, CANCELAR, CAMBIAR, BORRAR, DIRECTO):
		assert error(evento, doctype, validado=evento in (CANCELAR, CAMBIAR, DIRECTO)) is None


@pytest.mark.parametrize("doctype", sorted(agentes.CON_APROBACION))
def test_lo_que_espera_una_aprobacion(doctype):
	assert error(GUARDAR, doctype) is None
	assert error(BORRAR, doctype) is None
	assert error(BORRAR, doctype, validado=True) == agentes.PIDE_APROBACION
	for evento in (VALIDAR, CANCELAR, CAMBIAR):
		assert error(evento, doctype) == agentes.PIDE_APROBACION
		assert error(evento, doctype, sin_permisos=True) == agentes.PIDE_APROBACION


def test_un_movimiento_de_inventario_depende_de_su_proposito():
	for proposito in ("Material Receipt", "Material Transfer"):
		assert error(VALIDAR, "Stock Entry", proposito=proposito) is None
		assert error(CANCELAR, "Stock Entry", proposito=proposito) is None
	for proposito in ("Material Issue", "Manufacture", "Send to Subcontractor", None):
		assert error(GUARDAR, "Stock Entry", proposito=proposito) is None
		assert error(VALIDAR, "Stock Entry", proposito=proposito) == agentes.PIDE_APROBACION
		assert error(CANCELAR, "Stock Entry", proposito=proposito) == agentes.PIDE_APROBACION
		assert error(BORRAR, "Stock Entry", proposito=proposito) is None


def test_una_entrega_con_su_dte_no_la_cancela_ni_la_cambia():
	assert error(CANCELAR, "Delivery Note", con_dte=True) == agentes.PIDE_APROBACION
	assert error(CAMBIAR, "Delivery Note", con_dte=True) == agentes.PIDE_APROBACION


def test_una_cuenta_bancaria_activa_no_la_toca():
	assert error(GUARDAR, "Bank Account", cuenta_activa=True) == agentes.PIDE_APROBACION
	assert error(BORRAR, "Bank Account", cuenta_activa=True) == agentes.PIDE_APROBACION


def test_lo_que_erpnext_cambia_sin_guardar_el_documento():
	assert error(DIRECTO, "Purchase Invoice", campos_directos=True) == agentes.PIDE_APROBACION
	assert error(DIRECTO, "Sales Invoice") is None
	assert error(DIRECTO, "Sales Order", campos_directos=True) is None


def test_una_devolucion_al_proveedor_espera_y_la_recepcion_no():
	for evento in (VALIDAR, CANCELAR):
		assert error(evento, "Purchase Receipt", es_devolucion=True) == agentes.PIDE_APROBACION
	assert error(GUARDAR, "Purchase Receipt", es_devolucion=True) is None
	assert error(VALIDAR, "Delivery Note", es_devolucion=True) is None


def test_una_compra_no_lleva_el_pago():
	for evento in (GUARDAR, VALIDAR):
		assert error(evento, "Purchase Invoice", pagada=True) == agentes.COMPRA_PAGADA


def test_no_borra_lo_de_otro():
	assert error(BORRAR, "File", ajeno=True) == agentes.NO_PUEDE
	assert error(BORRAR, "File", publico=True) is None
	assert error(GUARDAR, "Documento Recibido", ajeno=True) is None


def test_ventas_de_caja():
	assert error(GUARDAR, "Sales Invoice", en_caja=True) == agentes.VENTA_DE_CAJA
	for doctype in agentes.DE_CAJA:
		assert error(GUARDAR, doctype, sin_permisos=True) == agentes.VENTA_DE_CAJA


def test_automaticos():
	for doctype in agentes.AUTOMATICOS:
		assert error(GUARDAR, doctype, sin_permisos=True) == agentes.AUTOMATICO


@pytest.mark.parametrize("doctype", ["DTE", "Item Price", "Pricing Rule", "Coupon Code"])
def test_lo_que_se_transmite_y_los_precios_piden_aprobacion_siempre(doctype):
	assert error(GUARDAR, doctype, sin_permisos=True) == agentes.PIDE_APROBACION


@pytest.mark.parametrize("doctype", sorted(agentes.FICHAS))
def test_una_ficha_sin_revisar_la_cambia_y_una_revisada_no(doctype):
	assert error(GUARDAR, doctype, cambios=["tax_id"], sin_permisos=True) is None
	assert error(BORRAR, doctype) is None
	assert error(GUARDAR, doctype, revisada=True) is None
	assert error(GUARDAR, doctype, revisada=True, cambios=["tax_id"], sin_permisos=True) == (
		agentes.PIDE_APROBACION
	)
	assert error(BORRAR, doctype, revisada=True) == agentes.NO_PUEDE


def test_los_campos_que_no_llegan_a_un_dte_los_cambia_solo():
	assert error(GUARDAR, "Customer", revisada=True, cambios=["website", "customer_details"]) is None
	assert error(GUARDAR, "Customer", revisada=True, cambios=["website", "tax_id"]) == agentes.PIDE_APROBACION
	assert error(GUARDAR, "Item", revisada=True, cambios=["description"]) == agentes.PIDE_APROBACION
	for campos in agentes.LIBRES.values():
		assert not [c for c in campos if c.startswith("dte_")]


def test_solo_guarda():
	assert error(GUARDAR, "ToDo") is None
	assert error(GUARDAR, "File", publico=True) == agentes.NO_PUEDE
	assert error(BORRAR, "File", publico=True) is None


def test_lo_que_no_esta_en_la_lista_queda_cerrado():
	assert error(GUARDAR, "Server Script") == agentes.NO_PUEDE
	assert error(BORRAR, "Account") == agentes.NO_PUEDE
	# Lo que ERPNext escribe como consecuencia sigue pasando, salvo la configuración y los usuarios.
	assert error(GUARDAR, "GL Entry", sin_permisos=True) is None
	for doctype in agentes.CONFIGURACION:
		assert error(GUARDAR, doctype, sin_permisos=True) == agentes.NO_PUEDE
	for doctype in ("Sales Order", "Customer", "ToDo"):
		assert error(RENOMBRAR, doctype) == agentes.NO_PUEDE


def test_cada_documento_que_da_un_dte_esta_en_la_lista():
	"""Una entrega o un traslado se detiene al crear su registro DTE; los demás, al validarlos."""
	for doctype in DOCTYPES_DE_ORIGEN:
		if doctype not in ENTREGAS:
			assert error(VALIDAR, doctype) in (agentes.PIDE_APROBACION, agentes.VENTA_DE_CAJA), doctype
		assert doctype in agentes.CON_APROBACION | agentes.DE_CAJA | agentes.SIN_APROBACION, doctype


def test_roles_que_no_van_juntos():
	de_trabajo = ["Agente DTE", "Sales User", "Stock User"]
	assert agentes.error_de_roles("a@b.sv", de_trabajo, {"Item Manager"}) is None
	assert agentes.error_de_roles("a@b.sv", ["System Manager"], set()) is None
	assert agentes.error_de_roles("Administrator", de_trabajo, set()) == agentes.ROLES_QUE_NO_VAN_JUNTOS
	for rol in (*agentes.ROLES_INCOMPATIBLES, "Item Manager"):
		roles = [*de_trabajo, rol]
		assert agentes.error_de_roles("a@b.sv", roles, {"Item Manager"}) == agentes.ROLES_QUE_NO_VAN_JUNTOS


def test_reenviar_solo_al_correo_del_json():
	assert agentes.error_de_reenvio(None, "c@d.sv") is None
	assert agentes.error_de_reenvio(" C@d.sv ", "c@d.sv") is None
	assert agentes.error_de_reenvio("x@y.sv", "c@d.sv") == agentes.OTRO_CORREO
	assert agentes.error_de_reenvio(None, None) == agentes.OTRO_CORREO
	assert agentes.error_de_reenvio("x@y.sv", None) == agentes.OTRO_CORREO
