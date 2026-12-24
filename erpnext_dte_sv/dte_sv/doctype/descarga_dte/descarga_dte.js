{% include "erpnext_dte_sv/public/js/columnas.js" %}
{% include "erpnext_dte_sv/public/js/descarga.js" %}

(() => {
	const TABLA = "Descarga DTE documentos";
	const e = frappe.utils.escape_html;
	const COLUMNAS = [
		["sentido", "Emitido o recibido"], ["fecha", "Fecha"], ["numero_control", "Número"], ["tipo", "Tipo"], ["persona", "Cliente o proveedor"], ["total", "Total"],
		["estado", "Estado"], ["archivo", "Archivo"], ["sha256", "SHA-256"], ["codigo", "Código de generación"],
	].map(([fieldname, label]) => ({ fieldname, label }));
	const AL_ABRIR = ["sentido", "fecha", "numero_control", "tipo", "persona", "total", "archivo", "sha256"];
	const EN_CELULAR = ["persona", "total", "numero_control"];
	const boton = (texto, accion) => $(`<button type="button" class="btn btn-default btn-sm">${e(texto)}</button>`).on("click", accion);

	const huella = (sha256) => `<span title="${sha256}">${sha256.slice(0, 12)}…</span>
		<button type="button" class="btn btn-xs btn-default" data-copiar="${sha256}" aria-label="Copiar SHA-256">${frappe.utils.icon("copy", "xs")}</button>`;

	const REGISTRO = { Emitido: "DTE", Recibido: "Documento Recibido" };
	const CELDAS = {
		total: (f) => (f.moneda && f.moneda !== "USD" ? `${e(f.total)} ${e(f.moneda)}` : e(f.total)),
		archivo: (f) => `<div class="text-truncate" style="max-width: 10rem" title="${e(f.archivo)}">${e(f.archivo.split("/").pop()) || "—"}</div>`,
		numero_control: (f) => `<a href="${frappe.utils.get_form_link(REGISTRO[f.sentido], f.registro)}">${e(f.numero_control || "Sin número")}</a>`,
		sha256: (f) => (f.sha256 ? `<span class="text-nowrap">${huella(f.sha256)}</span>` : "—"),
	};

	const tabla = (encabezados, filas) => `<div class="table-responsive"><table class="table table-bordered mt-0 mb-3">
		<thead><tr>${encabezados.map((t) => `<th${t.monto ? ' class="text-right"' : ""}>${t.texto}</th>`).join("")}</tr></thead>
		<tbody>${filas.join("")}</tbody></table></div>`;

	function dibujar_zips(frm, d) {
		const $zips = $(`<div class="mb-4"><h4 class="mt-4 mb-2">Archivo ZIP</h4></div>`);
		d.zips.forEach((z) => {
			const cuando = `${z.disponible ? "Disponible hasta" : "Borrado"}: ${frappe.datetime.str_to_user(z.se_borra_el)}`;
			$(`<div class="d-flex flex-wrap align-items-center py-2 border-bottom" style="gap: var(--margin-sm)">
				<div class="flex-grow-1" style="min-width: 0; overflow-wrap: anywhere"><b>${e(z.nombre)}</b> · ${frappe.form.formatters.FileSize(z.tamano)}
				<div class="text-muted small">${cuando}<br>SHA-256: ${huella(z.sha256)}</div></div></div>`)
				.append(z.disponible ? boton("Descargar ZIP", () => erpnext_dte_sv.descarga.bajar_zip(frm.doc.name, z.nombre)) : "")
				.appendTo($zips);
		});
		return $zips;
	}

	function dibujar(frm) {
		const $detalle = frm.fields_dict.detalle.$wrapper.empty();
		if (!frm.doc.indice) return;
		const ver = { tipo: "", sentido: "", buscar: "", pagina: 0, elegidas: [] };
		const $resumen = $("<div></div>"), $lista = $("<div></div>");
		const $buscador = $(`<input type="search" class="form-control mb-3" placeholder="Buscar" aria-label="Buscar en los documentos">`);
		const visibles = () => {
			const elegidas = frappe.is_mobile() ? EN_CELULAR : ver.elegidas.length ? ver.elegidas : AL_ABRIR;
			return elegidas.map((c) => COLUMNAS.find((x) => x.fieldname === c)).filter(Boolean);
		};

		const leer = () => {
			const pedido = { nombre: frm.doc.name, buscar: ver.buscar, tipo: ver.tipo, sentido: ver.sentido, pagina: ver.pagina };
			ver.pedido = pedido;
			return frappe.xcall("erpnext_dte_sv.descarga.detalle", pedido).then((d) => {
				if (ver.pedido !== pedido) return; // ya se pidió otra cosa
				const sentidos = Object.keys(REGISTRO).filter((s) => d.resumen.some((r) => s in r));
				$resumen.html(tabla([{ texto: "Tipo" }, ...sentidos.map((s) => ({ texto: `${s}s`, monto: 1 }))], [
					...d.resumen.map((r) => `<tr><td>${e(r.tipo)}</td>${sentidos.map((s) => `<td class="text-right">${r[s]
						? `<a href="#" style="text-decoration: underline" aria-pressed="${r.tipo === ver.tipo && s === ver.sentido}"
							data-tipo="${e(r.tipo)}" data-sentido="${s}">${r[s]}</a>` : 0}</td>`).join("")}</tr>`),
					`<tr><th>Total</th>${sentidos.map((s) => `<th class="text-right">${d.resumen.reduce((n, r) => n + r[s], 0)}</th>`).join("")}</tr>`]));
				$lista.html(tabla(
					visibles().map((c) => ({ texto: c.label, monto: c.fieldname === "total" })),
					d.filas.map((f) => `<tr>${visibles().map(({ fieldname: c }) =>
						`<td${c === "total" ? ' class="text-right"' : ""}>${CELDAS[c] ? CELDAS[c](f) : e(f[c])}</td>`).join("")}</tr>`)));
				if (!d.total) $lista.html(`<p class="text-muted">Ningún documento con ese dato</p>`);
				const paginas = Math.ceil(d.total / d.por_pagina);
				const $pie = $(`<div class="d-flex align-items-center" style="gap: var(--margin-sm)"><span class="text-muted flex-grow-1">${
					d.total === 1 ? "1 documento" : `${d.total} documentos`}</span></div>`).appendTo($lista);
				if (ver.tipo) $pie.prepend(boton(`${ver.tipo}, ${ver.sentido.toLowerCase()}s ✕`, () => { ver.tipo = ver.sentido = ""; ver.pagina = 0; leer(); }).attr("aria-label", "Quitar el filtro"));
				if (paginas > 1) $pie.append(
					boton("Anterior", () => { ver.pagina--; leer(); }).prop("disabled", !ver.pagina),
					`<span>${ver.pagina + 1} de ${paginas}</span>`,
					boton("Siguiente", () => { ver.pagina++; leer(); }).prop("disabled", ver.pagina + 1 >= paginas));
				return d;
			});
		};

		$resumen.on("click", "[data-tipo]", (ev) => {
			ev.preventDefault();
			const { tipo, sentido } = ev.currentTarget.dataset;
			Object.assign(ver, { tipo, sentido, pagina: 0 });
			leer();
		});
		$detalle.off("click.dte").on("click.dte", "[data-copiar]", (ev) => frappe.utils.copy_to_clipboard(ev.currentTarget.dataset.copiar));
		$buscador.on("input", frappe.utils.debounce(() => {
			Object.assign(ver, { buscar: $buscador.val(), pagina: 0 });
			leer();
		}, 300));
		erpnext_dte_sv.columnas.leer(TABLA).then((elegidas) => {
			ver.elegidas = elegidas;
			leer().then((d) => {
				$detalle.append(dibujar_zips(frm, d), `<h4 class="mt-4 mb-2">Resumen</h4>`, $resumen, `<h4 class="mt-4 mb-2">Documentos</h4>`, $buscador, $lista);
				if (d.repetir) frm.page.set_primary_action("Preparar otra vez", () => erpnext_dte_sv.descarga.repetir(frm.doc.name));
			});
		});
		if (!frappe.is_mobile()) {
			frm.add_custom_button("Columnas", () => {
				const elegidas = visibles();
				const demas = COLUMNAS.filter((c) => !elegidas.includes(c)).map((c) => ({ ...c, hidden: 1 }));
				erpnext_dte_sv.columnas.elegir(TABLA, [...elegidas, ...demas], (nuevas) => {
					ver.elegidas = nuevas;
					leer();
				});
			});
		}
		frm.add_custom_button("Descargar CSV", () => erpnext_dte_sv.descarga.bajar_indice(frm.doc.name));
	}

	frappe.ui.form.on("Descarga DTE", {
		refresh(frm) {
			const es_prueba = frm.doc.clase === "Prueba del respaldo";
			frm.disable_save();
			const lista = es_prueba ? "Prueba del respaldo" : "Archivos del mes";
			frm.page.set_breadcrumbs([{ label: lista, href: `/desk/descarga-dte?clase=${encodeURIComponent(lista)}` }, { label: frm.doc.periodo }]);
			// El índice se baja con «Descargar CSV», que revisa que no haya cambiado.
			frm.attachments?.parent.hide();
			frm.set_df_property("cantidad", "label", es_prueba ? "Archivos" : "Documentos");
			clearTimeout(frm.espera);
			if (frm.doc.estado === "En proceso") frm.espera = setTimeout(() => cur_frm === frm && frm.reload_doc(), 5000);
			dibujar(frm);
			if (frm.doc.estado === "Interrumpida" && !es_prueba) {
				frm.page.set_primary_action("Preparar otra vez", () => erpnext_dte_sv.descarga.repetir(frm.doc.name));
			}
		},
	});
})();
