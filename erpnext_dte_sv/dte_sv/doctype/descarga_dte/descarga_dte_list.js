{% include "erpnext_dte_sv/public/js/descarga.js" %}

// «Archivos del mes»: las descargas pedidas, con el botón de su ZIP.
frappe.listview_settings["Descarga DTE"] = {
	hide_name_column: true,
	hide_name_filter: true,
	add_fields: ["con_zip", "clase", "estado"],
	filters: [["clase", "=", "Archivos del mes"]],
	get_indicator(d) {
		const { color } = frappe.get_meta("Descarga DTE").states.find((s) => s.title === d.estado);
		return [d.estado, color.toLowerCase(), `estado,=,${d.estado}`];
	},
	button: {
		show: (d) => d.clase === "Archivos del mes" && d.estado !== "En proceso",
		get_label: (d) => (d.con_zip ? "Descargar ZIP" : "Preparar otra vez"),
		get_description: (d) => d.periodo,
		action(d) {
			const { abrir, bajar_zip, repetir } = erpnext_dte_sv.descarga;
			if (!d.con_zip) return repetir(d.name);
			frappe.xcall("erpnext_dte_sv.descarga.detalle", { nombre: d.name }).then(({ zips }) =>
				zips.length === 1 ? bajar_zip(d.name, zips[0].nombre) : abrir(d.name));
		},
	},
	onload(lista) {
		lista.page.set_title("Archivos del mes");
		lista.page_title = "Archivos del mes";
		lista.set_breadcrumbs();
	},
	refresh: (lista) => lista.page.set_primary_action("Descargar un período", erpnext_dte_sv.descarga.pedir),
};
