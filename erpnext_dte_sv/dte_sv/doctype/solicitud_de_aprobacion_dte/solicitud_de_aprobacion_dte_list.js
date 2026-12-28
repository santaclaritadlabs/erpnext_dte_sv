frappe.listview_settings["Solicitud de Aprobacion DTE"] = {
	hide_name_column: true,
	add_fields: ["estado", "ambiente", "empresa"],
	get_indicator(d) {
		const { color } = frappe.get_meta("Solicitud de Aprobacion DTE").states.find((s) => s.title === d.estado);
		return [d.estado, color.toLowerCase(), `estado,=,${d.estado}`];
	},
	onload(lista) {
		// Varias a la vez, solo en Pruebas: útil para las pruebas que pide el MH.
		frappe.xcall("erpnext_dte_sv.aprobacion.hay_en_pruebas").then((hay) => {
			if (!hay) return;
			lista.page.add_actions_menu_item(__("Aprobar"), () => {
				const nombres = lista.get_checked_items(true);
				frappe.confirm(__("¿Aprobar {0} solicitudes?", [nombres.length]), () =>
					frappe.xcall("erpnext_dte_sv.aprobacion.aprobar_varias", { nombres }).then((fallos) => {
						lista.refresh();
						if (fallos.length) frappe.msgprint({ title: __("Sin aprobar"), indicator: "red", as_list: true,
							message: fallos.map((f) => frappe.utils.escape_html(`${f.solicitud}: ${f.error}`)) });
					}));
			}, false);
		});
	},
};
