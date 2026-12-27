// Solicitud de aprobación: solo lectura. Se aprueba en el documento, a la vista de lo que se aprueba, o aquí si trae los cambios.
frappe.ui.form.on("Solicitud de Aprobacion DTE", {
	async refresh(frm) {
		frm.disable_save();
		if (frm.doc.estado === "Pendiente" && frm.doc.documento) {
			frm.page.set_primary_action(__("Revisar documento"), () =>
				frappe.set_route("Form", frm.doc.documento_tipo, frm.doc.documento));
		}
		// Cada valor se ve completo, sin abrir la fila.
		frm.fields_dict.cambios.grid.wrapper.find(".grid-body .data-row, .grid-body .grid-static-col, .grid-body .static-area")
			.css({ height: "auto", maxHeight: "none", whiteSpace: "pre-line", overflow: "visible", overflowWrap: "anywhere" });
		const s = frm.doc;
		if (!s.documento && await frappe.xcall("erpnext_dte_sv.aprobacion.puede_resolver", { nombre: s.name }) && frm.doc.name === s.name) {
			erpnext_dte_sv.resolver_solicitud(frm, s);
		}
		if (frm.doc.__onload?.correo_con_error) frm.dashboard.set_headline_alert(__("El correo de esta solicitud no salió."), "orange");
	},
});
