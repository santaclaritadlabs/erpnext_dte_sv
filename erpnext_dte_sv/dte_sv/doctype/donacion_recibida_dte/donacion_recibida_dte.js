// «Donación recibida DTE» (ESP-015). Los valores los calcula el servidor (borrador); aquí solo se muestran.
const DONACION = "erpnext_dte_sv.dte_sv.doctype.donacion_recibida_dte.donacion_recibida_dte";

function donacion_calcular(frm) {
	if (frm.doc.docstatus !== 0 || !frm.doc.company || frm.__donacion_poniendo) return;
	clearTimeout(frm.__donacion);
	frm.__donacion = setTimeout(async () => {
		const pedido = (frm.__donacion_pedido = (frm.__donacion_pedido || 0) + 1);
		const r = await frappe.xcall(`${DONACION}.borrador`, { doc: frm.doc });
		if (pedido !== frm.__donacion_pedido || !r.campos) return; // ya hay un cálculo más nuevo
		frm.__entradas_usadas = r.entradas_usadas;
		frm.__donacion_poniendo = true;
		await frm.set_value(r.campos);
		(frm.doc.lineas || []).forEach((l) => Object.assign(l, r.lineas[l.name] || {}));
		if (r.pagos) {
			frm.clear_table("pagos");
			r.pagos.forEach((p) => frm.add_child("pagos", p));
		}
		frm.__donacion_poniendo = false;
		["lineas", "pagos", "seccion_pagos"].forEach((campo) => frm.refresh_field(campo));
	}, 400);
}

frappe.ui.form.on("Donacion recibida DTE", {
	setup(frm) {
		frappe.xcall("erpnext_dte_sv.eventos.empresas_que_emiten", { doctype: "Donacion recibida DTE" }).then((empresas) => (frm.__empresas = empresas));
		frm.set_query("company", () => ({ filters: { name: ["in", frm.__empresas || []] } }));
		frm.set_query("dte_establecimiento", () => ({ filters: { emisor: frm.doc.company, activo: 1 } }));
		frm.set_query("dte_punto_venta", () => ({
			filters: { establecimiento: frm.doc.dte_establecimiento, activo: 1 },
		}));
		frm.set_query("payment_entry", () => ({
			filters: { company: frm.doc.company, docstatus: 1, payment_type: "Receive", party_type: "Customer",
				party: frm.doc.customer, total_allocated_amount: 0, name: ["not in", ["", ...(frm.__entradas_usadas || [])]] },
		}));
		frm.set_query("registrado_en", "lineas", (doc, cdt, cdn) => {
			const cancelable = { docstatus: ["<", 2], company: doc.company };
			return { filters: locals[cdt][cdn].registrado_tipo ? cancelable : {} };
		});
	},
	onload(frm) {
		// «Modificar» copia hasta el asiento, que quedó cancelado con la donación: el conector crea otro.
		if (frm.is_new()) frm.doc.asiento = null;
	},
	refresh(frm) {
		donacion_calcular(frm);
		erpnext_dte_sv.botones_del_documento(frm);
	},
	company(frm) {
		if (frm.__donacion_poniendo) return;
		frm.doc.dte_establecimiento = frm.doc.dte_punto_venta = null;
		donacion_calcular(frm);
	},
	dte_establecimiento(frm) {
		if (!frm.__donacion_poniendo && frm.doc.dte_punto_venta) frm.set_value("dte_punto_venta", "");
	},
	customer(frm) {
		if (frm.__donacion_poniendo) return;
		frm.doc.contact_email = null;
		if (frm.doc.payment_entry) frm.set_value("payment_entry", "");
		donacion_calcular(frm);
	},
	payment_entry: (frm) => donacion_calcular(frm),
});

frappe.ui.form.on("Linea de donacion DTE", {
	tipo_donacion(frm, cdt, cdn) {
		// Las columnas fijas del tipo anterior no sirven para el nuevo.
		frappe.model.set_value(cdt, cdn, { unidad: "", depreciacion: 0 });
		donacion_calcular(frm);
	},
	item_code(frm, cdt, cdn) {
		if (locals[cdt][cdn].item_code) Object.assign(locals[cdt][cdn], { unidad: "", descripcion: "" });
		donacion_calcular(frm);
	},
	cantidad: (frm) => donacion_calcular(frm),
	valor_unitario: (frm) => donacion_calcular(frm),
	depreciacion: (frm) => donacion_calcular(frm),
	lineas_remove: (frm) => donacion_calcular(frm),
});
