{% include "erpnext_dte_sv/public/js/descarga.js" %}

(() => {
	const ACCIONES = { "Cambiar contraseña de la API": "cambiar_api", "Reemplazar certificado": "reemplazar_certificado", "Probar respaldo": "probar_respaldo" };

	frappe.query_reports["Estado del conector"] = {
		filters: [{ fieldname: "empresa", label: "Empresa", fieldtype: "Link", options: "Emisor DTE", reqd: 1,
			default: localStorage.getItem("dte_empresa") || Object.keys(frappe.boot.dte_emisores || {})[0] }],
		formatter(valor, fila, columna, datos, original) {
			const e = frappe.utils.escape_html;
			if (columna.fieldname === "situacion") {
				const pildora = `<span class="indicator-pill ${datos.color}">${e(valor)}</span>`;
				return datos.enlace ? `<a href="${frappe.utils.get_form_link(...datos.enlace)}">${pildora}</a>` : pildora;
			}
			if (columna.fieldname === "accion") {
				return valor ? `<button type="button" class="btn btn-default btn-xs" data-accion="${ACCIONES[valor]}">${e(valor)}</button>` : "";
			}
			return original(valor, fila, columna, datos);
		},
		onload(reporte) {
			reporte.$report.on("click", "[data-accion]", (ev) => {
				const accion = ev.currentTarget.dataset.accion;
				const empresa = reporte.get_filter_value("empresa");
				if (accion === "probar_respaldo") return erpnext_dte_sv.descarga.probar(empresa);
				frappe.route_hooks.after_load = (frm) => frm.trigger(accion);
				frappe.set_route("Form", "Emisor DTE", empresa);
			});
		},
	};
})();
