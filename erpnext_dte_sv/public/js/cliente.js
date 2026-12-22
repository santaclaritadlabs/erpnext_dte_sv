frappe.ui.form.on("Customer", {
	...erpnext_dte_sv.eventos_de_la_persona,
	async setup(frm) {
		const tipos = await erpnext_dte_sv.tipos_de_la_persona(frm);
		frm.set_query("dte_tipo_dte_habitual", () => ({ filters: { name: ["in", tipos] } }));
	},
	customer_type: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	customer_primary_address: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
});
