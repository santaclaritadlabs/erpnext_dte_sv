// Liquidación a mandante: la persona elige el mandante y pulsa «Traer documentos»; las filas y los montos los pone el servidor.
frappe.ui.form.on("Liquidacion a Mandante DTE", {
	setup(frm) {
		frm.set_query("company", () => ({ filters: { name: ["in", frm.__dte_empresas || []] } }));
		frm.set_query("customer", () => ({ filters: { dte_es_mandante: 1 } }));
		frm.set_query("dte_establecimiento", () => ({ filters: { emisor: frm.doc.company, activo: 1 } }));
		frm.set_query("dte_punto_venta", () => ({ filters: { establecimiento: frm.doc.dte_establecimiento, activo: 1 } }));
	},
	async onload(frm) {
		if (frm.is_new()) frm.__dte_empresas = await frappe.xcall("erpnext_dte_sv.eventos.empresas_que_liquidan");
	},
	refresh(frm) {
		erpnext_dte_sv.botones_del_documento(frm);
		if (frm.doc.docstatus !== 0) return;
		proponer(frm);
		frm.add_custom_button(__("Traer documentos"), async () => {
			if (!frm.doc.company || !frm.doc.customer) return frappe.msgprint(__("Elige primero la empresa y el mandante."));
			const { message } = await frm.call("traer_documentos");
			frm.dirty();
			frm.refresh_fields();
			if (message) frappe.msgprint(message);
		});
	},
	company(frm) {
		frm.doc.dte_punto_venta = frm.doc.dte_establecimiento = null;
		vaciar(frm);
		proponer(frm);
	},
	customer: (frm) => vaciar(frm),
	dte_establecimiento: (frm) => frm.set_value("dte_punto_venta", ""),
});

// Los documentos son de la empresa y del mandante que se habían elegido.
function vaciar(frm) {
	frm.clear_table("documentos");
	frm.refresh_field("documentos");
}

async function proponer(frm) {
	if (!frm.doc.company || frm.doc.dte_punto_venta) return;
	const v = await frappe.xcall("erpnext_dte_sv.eventos.valores_propuestos", { doctype: frm.doctype, company: frm.doc.company });
	if (!v.aplica) return;
	await frm.set_value("dte_establecimiento", v.dte_establecimiento || "");
	await frm.set_value("dte_punto_venta", v.dte_punto_venta || "");
}
