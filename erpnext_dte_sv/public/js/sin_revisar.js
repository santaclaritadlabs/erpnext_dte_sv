// Un cliente, proveedor o artículo que creó un agente: una persona lo revisa una vez. Si se ofrece lo decide el servidor (registros.al_abrir).
["Customer", "Supplier", "Item"].forEach((doctype) => {
	if (frappe.ui.form.handlers[doctype]?.dte_sin_revisar_listo) return; // el archivo se carga con varios formularios
	frappe.ui.form.on(doctype, {
		dte_sin_revisar_listo() {},
		refresh(frm) {
			if (!frm.doc.__onload?.dte_revisar || !frm.doc.dte_sin_revisar) return;
			frm.dashboard.add_comment(__("Lo creó un agente y nadie lo ha revisado."), "orange", true);
			frm.add_custom_button(__("Marcar como revisado"), () =>
				frappe.xcall("erpnext_dte_sv.registros.marcar_como_revisado", { doctype: frm.doctype, name: frm.doc.name })
					.then(() => frm.reload_doc()));
		},
	});
});
