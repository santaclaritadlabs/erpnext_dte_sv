// Pago a un proveedor: el tipo de renta del anticipo (ESP-016). El servidor dice si se pide y cuál se propone.
async function dte_renta_del_pago(frm) {
	if (!frm.fields_dict.dte_tipo_renta) return;
	const r = frm.doc.docstatus === 0 && frm.doc.party && frm.doc.company
		? await frappe.xcall("erpnext_dte_sv.renta_compra.del_pago", { doc: frm.doc })
		: { calcula: false };
	dte_marcar(frm, "__dte_calcula_renta", r.calcula);
	dte_marcar(frm, "__dte_pregunta_lugar", r.pregunta_lugar);
	dte_marcar(frm, "__dte_constancia_entregada", r.constancia_entregada);
	// Con el cálculo activo, la categoría de ERPNext la pone el conector.
	["apply_tds", "tax_withholding_category"].forEach((c) => frm.toggle_enable(c, !r.calcula));
	["dte_tipo_renta", "dte_lugar_servicio", "dte_constancia_entregada"].forEach((c) => frm.refresh_field(c));
	if (r.tipo && !frm.doc.dte_tipo_renta) frm.set_value("dte_tipo_renta", r.tipo);
}

// Pago de un cliente: la renta que él retuvo. El servidor propone el monto; la persona confirma, y puede cambiar la tabla.
async function dte_renta_del_cobro(frm) {
	if (!frm.fields_dict.dte_renta_de_clientes) return;
	const r = frm.doc.party_type === "Customer" && frm.doc.party && frm.doc.company
		? await frappe.xcall("erpnext_dte_sv.renta_cobro.del_cobro", { doc: frm.doc })
		: { aplica: false };
	dte_marcar(frm, "__dte_renta_de_clientes", r.aplica);
	["dte_seccion_renta_clientes", "dte_renta_de_clientes"].forEach((c) => frm.refresh_field(c));
	// Validado el pago, solo se completa la constancia.
	const tabla = frm.fields_dict.dte_renta_de_clientes.grid;
	tabla.cannot_add_rows = tabla.cannot_delete_rows = frm.doc.docstatus !== 0;
	tabla.refresh();
	return r;
}

const dte_facturas_preguntadas = new Set();

// Se pregunta una vez por cobro, al guardar, cuando ya están la factura y el monto.
async function dte_preguntar_renta(frm) {
	const { filas = [], pregunta } = (await dte_renta_del_cobro(frm)) || {};
	const clave = JSON.stringify([frm.docname, filas]);
	if (!filas.length || dte_facturas_preguntadas.has(clave)) return;
	dte_facturas_preguntadas.add(clave);
	const incluida = filas.filter((f) => f.completa).reduce((s, f) => s + f.monto, 0);
	const recibido = flt(frm.doc.paid_amount - incluida, 2);
	const cifra = (n) => format_currency(n, frappe.get_doc(":Company", frm.doc.company).default_currency);
	const detalle = filas.map((f) => `<li>${frappe.utils.escape_html(f.factura)}: ${f.tasa} % ${__("de")} ${cifra(f.base)}</li>`).join("");
	const cambio = incluida ? `<p>${__("Si lo hizo, el monto recibido pasa de {0} a {1}.", [cifra(frm.doc.paid_amount), cifra(recibido)])}</p>` : "";
	const retuvo = await new Promise((responder) => {
		const cuadro = new frappe.ui.Dialog({
			title: __("Renta retenida por el cliente"),
			fields: [{ fieldtype: "HTML", options: `<p>${frappe.utils.escape_html(pregunta)}</p><ul>${detalle}</ul>${cambio}` }],
			primary_action_label: __("Sí, la retuvo"),
			primary_action: () => { responder(true); cuadro.hide(); },
			secondary_action_label: __("No"),
			secondary_action: () => cuadro.hide(),
			on_hide: () => responder(false),
		});
		cuadro.show();
	});
	if (!retuvo) return;
	if (incluida) await frm.set_value("paid_amount", recibido);
	filas.forEach(({ factura, base, tasa, monto }) => frm.add_child("dte_renta_de_clientes", { factura, base, tasa, monto }));
	frm.refresh_field("dte_renta_de_clientes");
}

frappe.ui.form.on("Payment Entry", {
	setup(frm) {
		frm.set_query("factura", "dte_renta_de_clientes", () => ({ filters: { name: ["in", (frm.doc.references || [])
			.filter((f) => f.reference_doctype === "Sales Invoice").map((f) => f.reference_name)] } }));
	},
	validate: dte_preguntar_renta,
	refresh(frm) {
		dte_renta_del_pago(frm);
		dte_renta_del_cobro(frm);
		erpnext_dte_sv.constancia_del_documento(frm);
	},
	...Object.fromEntries(["company", "party", "payment_type"].map((campo) => [campo, (frm) => {
		dte_renta_del_pago(frm);
		dte_renta_del_cobro(frm);
	}])),
	posting_date: dte_renta_del_pago,
	dte_tipo_renta: dte_renta_del_pago,
});

// El monto sigue a la base y a la tasa.
const dte_monto_retenido = (frm, dt, dn) => {
	const f = locals[dt][dn];
	if (f.base && f.tasa) frappe.model.set_value(dt, dn, "monto", flt((f.base * f.tasa) / 100, 2));
};
frappe.ui.form.on("Renta retenida por cliente", { base: dte_monto_retenido, tasa: dte_monto_retenido });
