// El visto bueno a lo que hace un agente (ESP-018). Quién aprueba lo decide el servidor (erpnext_dte_sv.aprobacion); aquí solo se dibuja.
frappe.provide("erpnext_dte_sv");

const APROBACION = "erpnext_dte_sv.aprobacion";

erpnext_dte_sv.resolver_solicitud = function (frm, s) {
	const listo = () => frm.reload_doc();
	const aprobar = (solicitud) => frappe.xcall(`${APROBACION}.aprobar`, { nombre: s.name, solicitud });
	const datos = JSON.parse(s.solicitud || "null");
	const cuadros = {
		"Invalidar": () => erpnext_dte_sv.cuadro_invalidar(frm, frm.doc.name, { datos, enviar: aprobar }),
		"Corregir la invalidación": () => erpnext_dte_sv.cuadro_corregir_invalidacion(frm, { datos, enviar: aprobar }),
		"Corregir la nota de remisión": () => erpnext_dte_sv.cuadro_corregir_nre(frm, frm.doc.name, { datos, enviar: aprobar }),
	};
	frm.page.set_primary_action(__("Aprobar"), cuadros[s.que] || (() =>
		frappe.confirm(s.que === "Guardar los cambios" ? __("¿Guardar estos cambios?")
			: s.pagos?.length ? __("¿Aprobar la factura y registrar su pago?") : __("¿Aprobar este documento?"), () => aprobar().then(listo))));
	frm.add_custom_button(__("Rechazar"), () =>
		frappe.prompt({ fieldname: "motivo", fieldtype: "Small Text", label: __("Motivo"), reqd: 1 },
			(v) => frappe.xcall(`${APROBACION}.rechazar`, { nombre: s.name, motivo: v.motivo }).then(listo),
			__("Rechazar"), __("Rechazar")));
};

erpnext_dte_sv.aprobacion_del_documento = async function (frm) {
	if (frm.is_new()) return;
	const nombre = frm.doc.name;
	const r = await frappe.xcall(`${APROBACION}.del_documento`, { doctype: frm.doctype, name: nombre });
	if (frm.doc.name !== nombre) return; // ya se abrió otro
	const e = (t) => frappe.utils.escape_html(t || "");
	if (r.espera) {
		const quien = e(frappe.user.full_name(r.solicitud.pedida_por));
		frm.dashboard.add_comment(r.solicitud.que === "Validar" ? __("{0} pidió aprobar este documento", [quien])
			: __("{0} pidió: {1}", [quien, e(r.solicitud.que)]), "orange", true);
	} else if (r.solicitud) {
		frm.dashboard.add_comment(__("Rechazada: {0}", [e(r.solicitud.motivo)]), "red", true);
	}
	r.pagos.forEach(([pago, modo, cuenta, monto]) => frm.dashboard.add_comment(__("Al aprobar se registra también el pago {0}: {1}, {2}, cuenta {3}",
		[frappe.utils.get_form_link("Payment Entry", pago, true), format_currency(monto, frm.doc.currency), e(__(modo)), e(cuenta)]), "orange", true));
	if (r.solicitud || r.ajeno) { // sobra el «Valide este documento para confirmar» de Frappe; los demás avisos se quedan
		const sobra = __("Submit this document to confirm");
		frm.layout.message.find(".form-message").filter((_, m) => $(m).text().trim() === sobra).remove();
	}
	if (r.espera && r.aprueba) erpnext_dte_sv.resolver_solicitud(frm, { ...r.solicitud, pagos: r.pagos });
	else if (r.ajeno && frm.doc.docstatus === 0 && !frm.is_dirty()) frm.page.clear_primary_action(); // lo valida su aprobador
};

// El archivo se carga con varios formularios.
if (!erpnext_dte_sv.aprobacion_registrada) {
	erpnext_dte_sv.aprobacion_registrada = true;
	["Sales Invoice", "Purchase Invoice", "Payment Entry", "Payment Request", "Payment Order", "Journal Entry", "Bank Account",
		"Stock Reconciliation", "Delivery Note", "Stock Entry", "Purchase Receipt", "Liquidacion a Mandante DTE", "Donacion recibida DTE", "DTE",
	].forEach((doctype) => frappe.ui.form.on(doctype, { refresh: erpnext_dte_sv.aprobacion_del_documento }));
}
