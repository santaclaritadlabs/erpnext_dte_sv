// «Corregir venta de caja cerrada» (ESP-009): el botón, su cuadro y el enlace a la venta que corrige a esta.
// Si el botón aparece y qué dice lo decide el servidor (erpnext_dte_sv.caja); aquí solo se dibuja.
frappe.provide("erpnext_dte_sv");

const CAJA = "erpnext_dte_sv.caja";
const caja_esc = (t) => frappe.utils.escape_html(t == null ? "" : String(t));

erpnext_dte_sv.seccion_caja = async function (frm) {
	const { doctype, name, docstatus, is_return, is_pos } = frm.doc;
	if (docstatus !== 1 || is_return || !(doctype === "POS Invoice" || is_pos)) return;
	const s = await frappe.xcall(`${CAJA}.de_la_venta`, { doctype, name });
	if (s.corregida_por) {
		frm.dashboard.add_comment(__("Corregida por {0}", [frappe.utils.get_form_link(doctype, s.corregida_por, true)]),
			"blue", true);
	}
	if (s.por_que_no && !s.corregida_por) frm.dashboard.add_comment(caja_esc(s.por_que_no), "orange", true);
	if (s.en_cierre) frm.page.clear_secondary_action(); // ERPNext no deja cancelar una venta que ya está en un cierre
	if (!s.boton) return;
	frm.add_custom_button(s.boton, () => erpnext_dte_sv.cuadro_corregir_caja(frm));
};

erpnext_dte_sv.cuadro_corregir_caja = async function (frm) {
	const { doctype, name } = frm.doc;
	const d = await frappe.xcall(`${CAJA}.datos_del_cuadro`, { doctype, name });
	const enlaces = [["Customer", d.cliente], ...new Map(d.lineas.map((l) => [l.articulo, ["Item", l.articulo]])).values()]
		.map(([dt, n]) => `<a href="${frappe.utils.get_form_link(dt, n)}" target="_blank">${caja_esc(n)}</a>`).join(" · ");
	const codigo = d.conserva ? __("La venta corregida conserva el código, el número de control y la fecha de su DTE.") :
		__("La venta corregida llevará un DTE nuevo, con la fecha de hoy.");
	let cuadro = null; // Frappe pide el get_query de «direccion» mientras arma el cuadro
	cuadro = new frappe.ui.Dialog({
		title: d.titulo,
		size: "large",
		fields: [
			{ fieldtype: "HTML", options: `<p><b>${__("Por qué el MH no aceptó la venta")}</b></p>
				<ul>${d.motivo.map((m) => `<li>${caja_esc(m)}</li>`).join("")}</ul>
				<p>${__("Se registran juntas la devolución de esta venta y la venta corregida, por el mismo total. La gaveta no cambia y el cierre anterior tampoco.")} ${codigo}</p>
				<p>${__("Si el dato equivocado está en la ficha del cliente o del artículo, corrígelo ahí antes de confirmar:")} ${enlaces}</p>` },
			{ fieldname: "turno", fieldtype: "Select", label: __("Caja donde se registra"), reqd: 1, options: d.turnos,
				default: d.turnos[0].value, description: __("Solo aparecen las cajas con el turno abierto hoy.") },
			{ fieldtype: "Section Break", label: __("Datos de la venta") },
			{ fieldname: "cliente", fieldtype: "Link", options: "Customer", label: __("Cliente"), reqd: 1, default: d.cliente,
				onchange: () => cuadro.get_value("cliente") !== d.cliente && cuadro.set_value("direccion", "") },
			{ fieldname: "direccion", fieldtype: "Link", options: "Address", label: __("Dirección"), default: d.direccion,
				get_query: () => ({ query: "frappe.contacts.doctype.address.address.address_query",
					filters: { link_doctype: "Customer", link_name: cuadro ? cuadro.get_value("cliente") : d.cliente } }) },
			{ fieldtype: "Column Break" },
			{ fieldname: "correo", fieldtype: "Data", options: "Email", label: __("Correo"), default: d.correo,
				description: __("Ahí se envía el DTE. Sin correo, se imprime.") },
			{ fieldname: "telefono", fieldtype: "Data", label: __("Teléfono"), default: d.telefono },
			{ fieldtype: "Section Break" },
			{ fieldname: "lineas", fieldtype: "Table", label: __("Descripción de cada línea"), cannot_add_rows: true,
				cannot_delete_rows: true, in_place_edit: true, data: d.lineas, fields: [
					{ fieldname: "articulo", fieldtype: "Data", label: __("Artículo"), read_only: 1, in_list_view: 1, columns: 3 },
					{ fieldname: "descripcion", fieldtype: "Data", label: __("Descripción"), in_list_view: 1, columns: 7 },
				] },
		],
		primary_action_label: __("Registrar la corrección"),
		primary_action: async (v) => {
			const lineas = d.lineas.map(({ fila, descripcion }) => ({ fila, descripcion }));
			const { turno, cliente, direccion, correo, telefono } = v;
			cuadro.disable_primary_action(); // un segundo clic pediría la misma corrección
			try {
				const nueva = await frappe.xcall(`${CAJA}.corregir`, { doctype, name, turno,
					cambios: { cliente, direccion, correo, telefono, lineas } });
				cuadro.hide();
				if (!correo) ofrecer_impresion(doctype, nueva);
				frappe.show_alert({ indicator: "green", message: __("{0} corregida por {1}", [name, nueva].map(caja_esc)) });
				frappe.set_route("Form", doctype, nueva);
			} finally {
				cuadro.enable_primary_action();
			}
		},
	});
	cuadro.show();
};

// Sin correo, el ticket corregido se imprime al sellarse y se guarda en la caja hasta que el cliente lo pida.
function ofrecer_impresion(doctype, venta) {
	const al_sellar = async (r) => {
		if (r.factura !== venta) return;
		frappe.realtime.off("dte_sellado", al_sellar);
		const [dte] = await frappe.xcall("erpnext_dte_sv.entrega.del_documento", { doctype, name: venta });
		const aviso = new frappe.ui.Dialog({ title: __("DTE de {0} sellado", [venta]), primary_action_label: __("Imprimir DTE"),
			primary_action: () => {
				const w = window.open(`/api/method/erpnext_dte_sv.entrega.imprimir?nombre=${encodeURIComponent(dte.name)}`);
				if (!w) return frappe.msgprint(__("Permite las ventanas emergentes para imprimir el DTE."));
				aviso.hide();
			} });
		aviso.$body.html(`<p>${__("La venta no tiene correo: imprime el DTE y guárdalo en la caja hasta que el cliente lo pida.")}</p>`);
		aviso.show();
	};
	frappe.realtime.on("dte_sellado", al_sellar);
}
