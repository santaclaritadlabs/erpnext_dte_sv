// Lo que tienen en común el registro de un DTE y el de un documento recibido: copiar un dato y bajar sus archivos.
{% include "erpnext_dte_sv/public/js/vista_reporte.js" %}

erpnext_dte_sv.copiar_y_descargar = function (frm, campos) {
	const d = frm.doc;
	frm.$wrapper.find(".dte-copiar").remove();
	campos.filter((campo) => d[campo]).forEach((campo) =>
		$(`<button type="button" class="btn btn-xs btn-default ml-2 dte-copiar" aria-label="Copiar" title="Copiar">${
			frappe.utils.icon("copy", "sm")}</button>`)
			.on("click", () => frappe.utils.copy_to_clipboard(d[campo]))
			.appendTo(frm.fields_dict[campo].$wrapper.find(".control-value")));
	(d.archivos || []).forEach((a) =>
		frm.add_custom_button(a.nombre, () => window.open(erpnext_dte_sv.descarga_de_archivo(d.name, a.nombre)), "Descargar"));
};
