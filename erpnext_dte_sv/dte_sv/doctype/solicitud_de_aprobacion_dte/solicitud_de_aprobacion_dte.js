// Solicitud de aprobación: solo lectura. Se aprueba en el documento, a la vista de lo que se aprueba.
frappe.ui.form.on("Solicitud de Aprobacion DTE", {
	refresh(frm) {
		frm.disable_save();
		if (frm.doc.estado === "Pendiente") {
			frm.page.set_primary_action(__("Revisar documento"), () =>
				frappe.set_route("Form", frm.doc.documento_tipo, frm.doc.documento));
		}
		if (frm.doc.__onload?.correo_con_error) frm.dashboard.set_headline_alert(__("El correo de esta solicitud no salió."), "orange");
	},
});
