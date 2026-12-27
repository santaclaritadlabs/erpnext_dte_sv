(() => {
	const pagina = frappe.pages["inicio-dte"];
	const BARRA = "Administración DTE";
	pagina.on_page_show = (wrapper) => {
		// Desde un menú de ERPNext, Frappe deja a la izquierda ese menú: se cambia por el de la sección, sin otro paso en «Atrás».
		const { current_shell, shell_slug } = frappe.router;
		if (current_shell && current_shell !== BARRA) {
			frappe.route_flags.replace_route = true;
			frappe.set_route(`/desk/${shell_slug(BARRA)}/inicio-dte`);
		} else wrapper.leer();
	};
	pagina.on_page_load = (wrapper) => erpnext_dte_sv.pantalla(wrapper, "Inicio", "inicio", ($cuerpo, r) => {
		const { asuntos, aviso, estado, tarjeta } = erpnext_dte_sv.asuntos;

		estado(r).appendTo($cuerpo);

		if (r.al_dia) {
			aviso("Nada pendiente", r.revision).appendTo($cuerpo);
		} else if (r.total) {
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

		// La Conciliación lee todo el mes: Inicio no la espera.
		const $cierre = $("<div></div>").appendTo($cuerpo);
		frappe.xcall("erpnext_dte_sv.conciliacion.cierre", { empresa: r.empresa }).then((c) => {
			if (!c) return;
			const reporte = (nombre) =>
				`/app/query-report/${encodeURIComponent(nombre)}?${$.param({ empresa: r.empresa, desde: c.desde, hasta: c.hasta })}`;
			const paso = (nombre, destino, falta = "") =>
				 `<li class="d-flex align-items-center py-2" style="gap: var(--margin-sm)">
					<span class="flex-grow-1">${nombre}</span>${falta}
					<a class="btn btn-default btn-sm" href="${destino}" aria-label="Abrir ${nombre}">Abrir</a></li>`;
			const recibidos = `/app/documento-recibido/view/report?${$.param({ empresa: r.empresa,
				fecha_emision: JSON.stringify(["Between", [c.desde, c.hasta]]) })}`;
			const como_va = (texto, color) => `<span class="indicator-pill ${color}">${texto}</span>`;
			const pedida = c.descarga_pedida ? `<span class="text-muted">Pedida el ${frappe.datetime.str_to_user(c.descarga_pedida)}</span>` : "";
			tarjeta(`Cierre de ${c.mes}`).append(`<ol class="list-unstyled mb-0">
				${paso("Conciliación", reporte("Conciliacion"), como_va(c.texto, c.color))}
				${paso("Documentos recibidos", recibidos, como_va(...c.recibidos))}
				${paso("Resumen del período", reporte("Resumen del periodo"))}
				${paso("Archivos del mes", "/app/descarga-dte", pedida)}</ol>`).appendTo($cierre);
		});
	});
})();
