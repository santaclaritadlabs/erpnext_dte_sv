const DTE_PASAPORTE = "03"; // CAT-022

frappe.ui.form.on("Supplier", {
	...erpnext_dte_sv.eventos_de_la_persona,
	async setup(frm) {
		await erpnext_dte_sv.tipos_de_la_persona(frm);
		const campos = await frappe.xcall("erpnext_dte_sv.personas.campos_por_tipo");
		frm.__dte_con_domicilio = campos.dte_domiciliado;
		// Calcular la renta también usa estos datos, aunque ninguna empresa emita DTE de compra.
		if (campos.dte_domiciliado) frm.toggle_display("dte_seccion", true);
		Object.entries(campos).forEach(([campo, se_muestra]) => frm.toggle_display(campo, se_muestra));
	},
	supplier_type: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	supplier_primary_address: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	dte_paraiso_fiscal: (frm) => frm.refresh_field("dte_motivo_paraiso"),
	dte_certificado_emision(frm) {
		const emision = frm.doc.dte_certificado_emision;
		if (emision && !frm.doc.dte_certificado_hasta)
			frm.set_value("dte_certificado_hasta", frappe.datetime.add_months(emision, 12));
	},
	dte_domiciliado: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	dte_tipo_documento_identificacion(frm) {
		frm.__dte_preguntar = frm.__dte_con_domicilio && frm.doc.dte_tipo_documento_identificacion === DTE_PASAPORTE;
		return erpnext_dte_sv.proponer_en_la_persona(frm);
	},
	before_save(frm) {
		if (!frm.__dte_preguntar || !frm.__dte_pregunta) return;
		frm.__dte_preguntar = false;
		return new Promise((seguir) => {
			const responder = (domiciliado) => frm.set_value("dte_domiciliado", domiciliado).then(seguir);
			frappe.confirm(frm.__dte_pregunta, () => responder(1), () => responder(0), __("Sí"), __("No"));
		});
	},
});
