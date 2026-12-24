(() => {
	const pagina = frappe.pages["por-atender-dte"];
	pagina.on_page_show = (wrapper) => wrapper.leer();
	pagina.on_page_load = (wrapper) => erpnext_dte_sv.pantalla(wrapper, "Por atender", "por_atender", ($cuerpo, r, page) => {
		const { asuntos, aviso, estado, tarjeta } = erpnext_dte_sv.asuntos;
		page.clear_menu();
		if (!r.asuntos.length) {
			(r.al_dia ? aviso("Nada pendiente", r.revision) : estado(r)).appendTo($cuerpo);
			return;
		}
		page.add_menu_item("Exportar o imprimir", () =>
			frappe.set_route("query-report", "Asuntos por atender", { empresa: r.empresa }));
		tarjeta().append(asuntos(r.asuntos)).appendTo($cuerpo);
	});
})();
