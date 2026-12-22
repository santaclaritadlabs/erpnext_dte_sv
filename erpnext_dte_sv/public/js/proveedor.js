const DTE_PASAPORTE = "03"; // CAT-022

frappe.ui.form.on("Supplier", {
	...erpnext_dte_sv.eventos_de_la_persona,
	async setup(frm) {
		erpnext_dte_sv.tipos_de_la_persona(frm);
		const campos = await frappe.xcall("erpnext_dte_sv.personas.campos_por_tipo");
		frm.__dte_con_domicilio = campos.dte_domiciliado;
		Object.entries(campos).forEach(([campo, se_muestra]) => frm.toggle_display(campo, se_muestra));
	},
	supplier_type: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	supplier_primary_address: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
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
