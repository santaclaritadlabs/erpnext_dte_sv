frappe.ui.form.on("Customer", {
	...erpnext_dte_sv.eventos_de_la_persona,
	async setup(frm) {
		const tipos = await erpnext_dte_sv.tipos_de_la_persona(frm);
		// La nota de remisión sale de la entrega: no es un tipo que se elija en una factura.
		const de_factura = tipos.filter((t) => t !== "04");
		frm.set_query("dte_tipo_dte_habitual", () => ({ filters: { name: ["in", de_factura] } }));
	},
	customer_type: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
	customer_primary_address: (frm) => erpnext_dte_sv.proponer_en_la_persona(frm),
});
