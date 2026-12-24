(() => {
	const pagina = frappe.pages["inicio-dte"];
	pagina.on_page_show = (wrapper) => wrapper.leer();
	pagina.on_page_load = (wrapper) => erpnext_dte_sv.pantalla(wrapper, "Inicio", "inicio", ($cuerpo, r) => {
		const e = frappe.utils.escape_html;
		const { asuntos, aviso, tarjeta } = erpnext_dte_sv.asuntos;

		$(`<div class="d-flex flex-wrap mb-4" style="gap: var(--margin-sm)"></div>`)
			.append(r.estado.map((f) =>
				$(`<a href="#" class="indicator-pill ${f.color}">${e(f.dato)}: ${e(f.situacion)}</a>`).on("click", (ev) => {
					ev.preventDefault();
					frappe.set_route("query-report", "Estado del conector", { empresa: r.empresa });
				})))
			.appendTo($cuerpo);

		if (!r.total) {
			aviso("Nada pendiente", r.revision).appendTo($cuerpo);
		} else {
			const cuantos = r.total === 1 ? "1 asunto por atender" : `${r.total} asuntos por atender`;
			const $tarjeta = tarjeta(r.con_fecha ? "Con fecha límite" : cuantos).appendTo($cuerpo);
			asuntos(r.asuntos).appendTo($tarjeta);
			if (r.total > r.asuntos.length) {
				$(`<a class="btn btn-default btn-sm mt-3" href="/app/por-atender-dte">Ver los ${r.total} asuntos</a>`).appendTo($tarjeta);
			}
		}

		const $busqueda = $(`<form class="d-flex" style="gap: var(--margin-sm)">
			<input type="search" class="form-control" aria-label="Buscar un DTE"
				placeholder="Cliente, factura, número de control, código de generación o sello">
			<button class="btn btn-default btn-sm">Buscar</button></form>`);
		$busqueda.on("submit", (ev) => {
			ev.preventDefault();
			const texto = $busqueda.find("input").val();
			frappe.xcall("erpnext_dte_sv.panel.buscar", { empresa: r.empresa, texto }).then((hallado) => {
				if (hallado.dte) frappe.set_route("Form", "DTE", hallado.dte);
				else if (hallado.filtros) frappe.set_route("List", "DTE", "Report", hallado.filtros);
				else if (texto.trim()) frappe.show_alert({ message: "Ningún DTE con ese dato", indicator: "orange" });
			});
		});
		tarjeta("Buscar un DTE").append($busqueda).appendTo($cuerpo);
	});
})();
