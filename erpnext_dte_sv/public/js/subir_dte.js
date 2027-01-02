// «Subir DTE»: los JSON originales de DTE que ERPNext perdió. Qué pasa con cada archivo lo decide el servidor (erpnext_dte_sv.originales).
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.subir_dte = (al_terminar) => {
	const SITUACIONES = {
		recuperado: [__("Recuperado"), "green"],
		ya_estaba: [__("Ya estaba"), "gray"],
		por_comprobar: [__("Por comprobar"), "orange"],
		no_se_guardo: [__("No se guardó"), "red"],
	};
	const e = frappe.utils.escape_html;
	const resultados = [];

	function fila({ archivo, situacion, texto, dte }) {
		const [rotulo, color] = SITUACIONES[situacion];
		const detalle = dte ? `<a href="${frappe.utils.get_form_link("DTE", dte)}" target="_blank">${e(texto)}</a>` : e(texto);
		return `<div class="d-flex flex-wrap align-items-center py-2 border-bottom" style="gap: var(--margin-sm)">
			<div class="flex-grow-1" style="flex-basis: 16rem; min-width: 0; overflow-wrap: anywhere"><b>${e(archivo)}</b><div>${detalle}</div></div>
			<span class="indicator-pill ${color}">${rotulo}</span></div>`;
	}

	function mostrar() {
		if (!resultados.length) return al_terminar();
		const cuadro = new frappe.ui.Dialog({ title: __("DTE subidos"), size: "large", fields: [{ fieldname: "lista", fieldtype: "HTML" }] });
		cuadro.fields_dict.lista.$wrapper.html(resultados.map(fila).join(""));
		cuadro.onhide = al_terminar;
		cuadro.show();
	}

	const cargador = new frappe.ui.FileUploader({
		dialog_title: __("Subir DTE"),
		method: "erpnext_dte_sv.originales.subir",
		allow_multiple: true,
		disable_file_browser: true,
		allow_web_link: false,
		allow_take_photo: false,
		allow_google_drive: false,
		allow_toggle_private: false,
		restrictions: { allowed_file_types: [".json"] },
		on_success: (_archivo, r) => r?.message && resultados.push(r.message),
	});
	cargador.dialog.onhide = mostrar;
};
