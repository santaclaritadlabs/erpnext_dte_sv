// «Corregir NRE» en una nota de entrega (ESP-013). Qué se puede corregir lo decide el servidor (erpnext_dte_sv.correccion).
erpnext_dte_sv.cuadro_corregir_nre = async function (frm, nombre, aprobacion) {
	const d = await frappe.xcall("erpnext_dte_sv.correccion.datos_del_cuadro", { nombre });
	const v = d.valores;
	const pedidas = Object.fromEntries((aprobacion?.datos.lineas || []).map((l) => [l.fila, l.ahora]));
	const cuadro = new frappe.ui.Dialog({
		title: __("Corregir NRE"),
		size: "large",
		fields: [
			{ fieldtype: "HTML", options: `<p>${inv_esc(__("El conector emite una nota nueva desde esta entrega y, cuando tenga sello, invalida la {0}. La entrega no se cancela.", [d.numero_control]))}</p>` },
			{ fieldname: "lineas", fieldtype: "Table", label: __("Bienes que salieron"), cannot_add_rows: true, cannot_delete_rows: true,
				in_place_edit: true, data: d.lineas.map((l) => ({ ...l, ahora: pedidas[l.fila] ?? l.ahora })),
				description: __("Baja la cantidad a lo que salió, o ponla en 0 para quitar la línea. La diferencia vuelve al almacén con una devolución. Lo que salió de más va en otra nota de entrega."),
				fields: [
					{ fieldname: "articulo", fieldtype: "Data", label: __("Artículo"), in_list_view: 1, read_only: 1, columns: 5 },
					{ fieldname: "unidad", fieldtype: "Data", label: __("Unidad"), in_list_view: 1, read_only: 1, columns: 1 },
					{ fieldname: "antes", fieldtype: "Float", label: __("Dice la nota"), in_list_view: 1, read_only: 1, columns: 2 },
					{ fieldname: "ahora", fieldtype: "Float", label: __("Salió"), in_list_view: 1, columns: 2 },
				] },
			{ fieldtype: "Section Break", label: __("Datos del envío") },
			{ fieldname: "transporter", fieldtype: "Link", options: "Supplier", label: __("Transportista"), default: v.transporter,
				get_query: () => ({ filters: { is_transporter: 1 } }) },
			{ fieldname: "vehicle_no", fieldtype: "Data", label: __("Placa"), default: v.vehicle_no },
			{ fieldname: "driver_name", fieldtype: "Data", label: __("Conductor"), default: v.driver_name },
			{ fieldtype: "Column Break" },
			{ fieldname: "dte_titulo_bienes", fieldtype: "Link", options: "Titulo de remision MH", label: __("Bienes remitidos a título de"),
				reqd: 1, default: v.dte_titulo_bienes, get_query: () => ({ filters: { name: ["in", d.titulos] } }) },
			{ fieldname: "shipping_address_name", fieldtype: "Link", options: "Address", label: __("Dirección de entrega"), reqd: 1,
				default: v.shipping_address_name, get_query: () => ({
					query: "frappe.contacts.doctype.address.address.address_query",
					filters: { link_doctype: "Customer", link_name: d.cliente } }) },
			{ fieldtype: "Section Break" },
			{ fieldname: "descripcion", fieldtype: "Small Text", label: __("Descripción"), reqd: 1, length: 200,
				description: __("Qué dato está mal. Ejemplo: Salieron 38 bolsas de cemento, no 40. El MH lo lee al invalidar la nota anterior.") },
			...inv_personas(d),
		],
		primary_action_label: __("Corregir"),
		primary_action(valores) {
			const solicitud = { ...valores, lineas: valores.lineas.map((l) => ({ fila: l.fila, ahora: flt(l.ahora) })) };
			for (const campo of ["transporter", "vehicle_no", "driver_name"]) solicitud[campo] = valores[campo] || ""; // el que se borró
			(aprobacion ? aprobacion.enviar(solicitud) : frappe.xcall("erpnext_dte_sv.correccion.corregir", { nombre, solicitud })).then(({ avisos, sin_nota }) => {
				cuadro.hide();
				frm.reload_doc();
				if (!avisos.length) return frappe.show_alert({ message: sin_nota || __("Nota corregida en cola"), indicator: "green" });
				frappe.msgprint({ title: __("Revisa la factura"), indicator: "orange", message: avisos.map((a) =>
					`<p>${inv_esc(a.texto)} <a href="${frappe.utils.get_form_link("Sales Invoice", a.factura)}">${inv_esc(a.factura)}</a></p>`).join("") });
			});
		},
	});
	cuadro.show();
	if (aprobacion) {
		const { lineas, ...demas } = inv_propuesta(aprobacion.datos, d);
		cuadro.set_values(demas);
	}
};
