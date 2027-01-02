(() => {
	const pagina = frappe.pages["por-atender-dte"];
	pagina.on_page_show = (wrapper) => wrapper.leer();
	pagina.on_page_load = (wrapper) => erpnext_dte_sv.pantalla(wrapper, "Por atender", "por_atender", ($cuerpo, r, page) => {
		const { asuntos, aviso, estado, tarjeta } = erpnext_dte_sv.asuntos;
		page.clear_menu();
		r.cargas.forEach((hoja) => page.add_menu_item(`Descargar Excel: ${hoja}`, () =>
			open_url_post("/api/method/erpnext_dte_sv.carga_excel.descargar", { empresa: r.empresa, hoja })));
		if (r.cargas.length) {
			page.add_menu_item("Subir Excel", () => new frappe.ui.FileUploader({
				method: "erpnext_dte_sv.carga.subir", dialog_title: "Subir Excel", allow_multiple: false, disable_file_browser: true,
				allow_toggle_private: false, restrictions: { allowed_file_types: [".xlsx"] },
				on_success: (_, { message }) => frappe.set_route("Form", "Data Import", message),
			}));
		}
		if (!r.asuntos.length) {
			(r.al_dia ? aviso("Nada pendiente", r.revision) : estado(r)).appendTo($cuerpo);
			return;
		}
		page.add_menu_item("Exportar o imprimir", () =>
			frappe.set_route("query-report", "Asuntos por atender", { empresa: r.empresa }));
		tarjeta().append(asuntos(r.asuntos)).appendTo($cuerpo);
	});
})();
