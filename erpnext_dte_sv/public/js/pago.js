// Pago a un proveedor: el tipo de renta del anticipo (ESP-016). El servidor dice si se pide y cuál se propone.
async function dte_renta_del_pago(frm) {
	if (!frm.fields_dict.dte_tipo_renta) return;
	const r = frm.doc.docstatus === 0 && frm.doc.party && frm.doc.company
		? await frappe.xcall("erpnext_dte_sv.renta_compra.del_pago", { doc: frm.doc })
		: { calcula: false };
	dte_marcar(frm, "__dte_calcula_renta", r.calcula);
	dte_marcar(frm, "__dte_pregunta_lugar", r.pregunta_lugar);
	// Con el cálculo activo, la categoría de ERPNext la pone el conector.
	["apply_tds", "tax_withholding_category"].forEach((c) => frm.toggle_enable(c, !r.calcula));
	["dte_tipo_renta", "dte_lugar_servicio"].forEach((c) => frm.refresh_field(c));
	if (r.tipo && !frm.doc.dte_tipo_renta) frm.set_value("dte_tipo_renta", r.tipo);
}

frappe.ui.form.on("Payment Entry", {
	refresh(frm) {
		dte_renta_del_pago(frm);
		erpnext_dte_sv.constancia_del_documento(frm);
	},
	company: dte_renta_del_pago,
	party: dte_renta_del_pago,
	payment_type: dte_renta_del_pago,
	posting_date: dte_renta_del_pago,
	dte_tipo_renta: dte_renta_del_pago,
});
