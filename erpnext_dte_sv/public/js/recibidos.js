// Subir lo que entregó un proveedor, desde «Documentos recibidos» o desde su factura de compra. Qué pasa con cada archivo lo decide el
// servidor (erpnext_dte_sv.recibidos).
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.recibidos = (() => {
	const METODO = "erpnext_dte_sv.recibidos.", DEL_PDF = "erpnext_dte_sv.recibidos_pdf.";
	const e = frappe.utils.escape_html;
	const COMPRA = "Purchase Invoice";
	const OTRO = "Otro archivo";
	const PAPEL = "Documento en papel", DE_UN_DTE = "PDF de un DTE";
	const RESULTADOS = {
		guardado: ["Guardado", "green"],
		ya_estaba: ["Ya estaba", "gray"],
		rechazado: ["No se guardó", "red"],
		falta_compra: ["Falta su compra", "orange"],
	};

	// pdf: el que acompaña a un JSON.
	async function enviar(metodo, archivo, { pdf, ...valores }) {
		const cuerpo = new FormData();
		if (archivo) cuerpo.append("file", archivo, archivo.name);
		if (pdf) cuerpo.append("pdf", pdf, pdf.name);
		Object.entries(valores).filter(([, v]) => v).forEach(([k, v]) => cuerpo.append(k, v));
		const r = await fetch(`/api/method/${metodo.includes(".") ? metodo : METODO + metodo}`, {
			method: "POST", body: cuerpo, headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token },
		});
		const respuesta = await r.json().catch(() => ({}));
		if (r.ok) return respuesta.message;
		const [primero] = JSON.parse(respuesta._server_messages || "[]");
		return { situacion: "rechazado", texto: primero ? frappe.utils.html2text(JSON.parse(primero).message) : "El servidor no pudo guardarlo." };
	}

	const confirmar = (texto) => new Promise((si) => frappe.confirm(e(texto), () => si(true), () => si(false)));

	// Lo que el servidor pregunta antes de guardar: con qué valor se contesta que sí, y qué pasa si se contesta que no.
	const PREGUNTAS = {
		otros_datos: { si: "reemplazar", no: (r) => ({ situacion: "ya_estaba", documento: r.documento }) },
		otro_dte: { si: "confirmado", no: () => ({ situacion: "rechazado", texto: "El PDF es de otro DTE." }) },
	};

	async function preguntando(metodo, archivo, valores) {
		const r = await enviar(metodo, archivo, valores);
		const pregunta = PREGUNTAS[r.situacion];
		if (!pregunta) return r;
		return (await confirmar(r.texto)) ? preguntando(metodo, archivo, { ...valores, [pregunta.si]: 1 }) : pregunta.no(r);
	}

	const subir = (archivo, valores) => preguntando("subir", archivo, valores);

	// Un cuadro con sus selectores de archivos. pide: los que hay que elegir; si es más de uno, cada uno con su rótulo. al_enviar recibe
	// los archivos en ese orden, los demás valores y cómo decir su avance en el botón.
	function cuadro({ titulo, acepta, multiple, pide = [{ rotulo: "Archivo", acepta }], campos = [], al_enviar }) {
		const dialogo = new frappe.ui.Dialog({
			title: titulo,
			fields: [...campos, { fieldname: "selector", fieldtype: "HTML", depends_on: `eval:!doc.adjunto || doc.adjunto === "${OTRO}"` }],
			primary_action_label: "Subir",
			async primary_action({ selector, ...valores }) {
				const vacio = selectores.find(({ $archivo, opcional }) => !opcional && !$archivo[0].files.length);
				if (vacio && (!valores.adjunto || valores.adjunto === OTRO)) return vacio.$archivo.trigger("focus");
				const archivos = multiple ? [...selectores[0].$archivo[0].files] : selectores.map(({ $archivo }) => $archivo[0].files[0]);
				dialogo.disable_primary_action();
				try {
					await al_enviar(archivos, valores, (texto) => dialogo.get_primary_btn().text(texto));
					dialogo.hide();
				} finally {
					dialogo.enable_primary_action();
				}
			},
		});
		const selectores = pide.map(({ rotulo, acepta, opcional }) => {
			const $grupo = $(`<label class="form-group" style="display: block">${pide.length > 1 ? `<span class="control-label ${opcional ? "" : "reqd"}">${rotulo}</span>` : ""}
				<input type="file" class="form-control" style="height: auto" aria-label="${rotulo}" accept="${acepta}" ${multiple ? "multiple" : ""} ${opcional ? "" : "required"}></label>`)
				.appendTo(dialogo.fields_dict.selector.$wrapper);
			return { opcional, $archivo: $grupo.find("input") };
		});
		dialogo.show();
		return dialogo;
	}

	// El PDF de una factura del exterior o de un documento en papel. adjunto: el File que la compra ya tiene.
	async function subir_pdf(compra, archivo, adjunto) {
		const r = await enviar("subir_pdf", archivo, { compra, archivo: adjunto });
		if (r.situacion !== "preguntar") return r;
		if (!(await confirmar(r.texto))) return { situacion: "rechazado", texto: "Es de otra compra." };
		return enviar("subir_pdf", archivo, { compra, archivo: adjunto, confirmado: 1 });
	}

	// De quién es un PDF que no acompaña a ningún JSON.
	function elegir_compra(archivo, empresa, compra) {
		return new Promise((listo) => {
			let respuesta = { situacion: "falta_compra" };
			const dialogo = new frappe.ui.Dialog({
				title: archivo.name,
				fields: [
					{ fieldname: "compra", label: "Factura de compra", fieldtype: "Link", options: COMPRA, reqd: 1, default: compra, read_only: compra ? 1 : 0,
						get_query: () => ({ filters: { company: empresa, docstatus: ["<", 2], dte_documento_recibido: ["is", "not set"] } }),
						change: async () => {
							const compra = dialogo.get_value("compra");
							const { botones } = compra ? await frappe.xcall(`${METODO}de_la_compra`, { compra }) : { botones: [] };
							dialogo.set_value("en_papel", botones.includes("papel") ? 1 : 0);
						} },
					{ fieldname: "en_papel", fieldtype: "Check", hidden: 1 },
					{ fieldname: "que_es", label: "¿Qué es?", fieldtype: "Select", options: ["", PAPEL, DE_UN_DTE], depends_on: "en_papel", mandatory_depends_on: "en_papel" },
				],
				primary_action_label: "Guardar",
				async primary_action({ compra, en_papel, que_es }) {
					respuesta = en_papel && que_es === DE_UN_DTE
						? { situacion: "rechazado", texto: "Sube también el JSON de ese DTE." }
						: await subir_pdf(compra, archivo);
					dialogo.hide();
				},
			});
			dialogo.onhide = () => listo(respuesta);
			dialogo.show();
		});
	}

	function mostrar(resultados, empresa, al_cerrar) {
		const dialogo = new frappe.ui.Dialog({ title: "Documentos subidos", size: "large", fields: [{ fieldname: "lista", fieldtype: "HTML" }] });
		const $lista = dialogo.fields_dict.lista.$wrapper;
		const dibujar = () => {
			$lista.empty();
			resultados.forEach((r) => {
				const [texto, color] = RESULTADOS[r.situacion];
				const $fila = $(`<div class="d-flex flex-wrap align-items-center py-2 border-bottom" style="gap: var(--margin-sm)">
					<div class="flex-grow-1" style="flex-basis: 16rem; min-width: 0; overflow-wrap: anywhere"><b>${e(r.archivo.name)}</b>${
						r.texto ? `<div class="text-muted">${e(r.texto)}</div>` : ""}</div>
					<span class="indicator-pill ${color}">${texto}</span></div>`).appendTo($lista);
				if (r.documento) $fila.append(`<a class="btn btn-default btn-sm" href="${frappe.utils.get_form_link("Documento Recibido", r.documento)}">Abrir</a>`);
				if (r.situacion === "falta_compra") $(`<button type="button" class="btn btn-default btn-sm">Elegir compra</button>`)
					.on("click", async () => { Object.assign(r, { documento: null, texto: null }, await elegir_compra(r.archivo, empresa)); dibujar(); })
					.appendTo($fila);
			});
		};
		dibujar();
		dialogo.onhide = al_cerrar;
		dialogo.show();
	}

	async function subir_varios(al_terminar) {
		const empresas = await frappe.xcall(`${METODO}empresas`);
		const en_uso = erpnext_dte_sv.empresa_en_uso()?.empresa;
		cuadro({
			titulo: "Subir documentos", acepta: ".json,.pdf", multiple: true,
			campos: [{ fieldname: "empresa", label: "Empresa", fieldtype: "Select", options: empresas, reqd: 1,
				default: empresas.includes(en_uso) ? en_uso : empresas[0], hidden: empresas.length < 2 }],
			async al_enviar(archivos, { empresa }, decir_avance) {
				const leidos = [];
				for (const archivo of archivos) {
					decir_avance(`Leyendo ${leidos.length + 1} de ${archivos.length}`);
					const r = await enviar(`${DEL_PDF}leer`, archivo, { empresa });
					leidos.push({ archivo, ...r, error: r.error || (r.situacion && r.texto) });
				}
				if (leidos.some((l) => l.pdf)) return revisar(leidos, empresa, al_terminar);
				await guardar(leidos.map((l) => ({ ...l, codigo: null })), {}, empresa, decir_avance, al_terminar);
			},
		});
	}

	// Lo que se leyó, después de revisarlo. Los JSON primero: cada PDF se agrega al documento de su DTE. guardados: los que ya estaban,
	// por su código.
	async function guardar(leidos, guardados, empresa, decir_avance, al_terminar) {
		const documentos = { ...guardados };
		const resultados = [];
		for (const { archivo, error, dte, codigo } of [...leidos].sort((a, b) => !!a.pdf - !!b.pdf)) {
			decir_avance(`Guardando ${resultados.length + 1} de ${leidos.length}`);
			let r;
			if (error) r = { situacion: "rechazado", texto: error };
			else if (dte) {
				r = await subir(archivo, { empresa });
				if (r.documento) documentos[dte.codigo] = r.documento;
			} else if (!codigo) r = { situacion: "falta_compra" };
			else if (documentos[codigo]) r = await enviar("agregar_pdf", archivo, { documento: documentos[codigo], confirmado: 1 });
			else r = { situacion: "rechazado", texto: "No se guardó el JSON de su DTE." };
			resultados.push({ archivo, ...r });
		}
		mostrar(resultados, empresa, al_terminar);
	}

	// A qué DTE va cada PDF, antes de guardar nada. Lo que el conector no pudo unir va primero.
	async function revisar(leidos, empresa, al_terminar) {
		const pdfs = leidos.filter((l) => l.pdf);
		const propuesta = await frappe.xcall(`${DEL_PDF}proponer`, {
			empresa,
			pdfs: pdfs.map(({ archivo, pdf }) => ({ archivo: archivo.name, ...pdf })),
			dtes: leidos.filter((l) => l.dte).map(({ archivo, dte }) => ({ ...dte, archivo: archivo.name })),
		});
		pdfs.forEach((l, i) => Object.assign(l, propuesta.pdfs[i]));
		const json_de = Object.fromEntries(leidos.filter((l) => l.dte).map((l) => [l.dte.codigo, l.archivo.name]));
		const direcciones = [];
		const dialogo = new frappe.ui.Dialog({
			title: "Revisar antes de guardar", size: "extra-large", fields: [{ fieldname: "lista", fieldtype: "HTML" }],
			primary_action_label: "Guardar",
			async primary_action() {
				const repetido = pdfs.find((l, i) => l.codigo && pdfs.findIndex((otro) => otro.codigo === l.codigo) < i);
				if (repetido) {
					frappe.show_alert({ message: `Dos PDF tienen el mismo DTE: ${e(repetido.archivo.name)}`, indicator: "orange" });
					return repetido.$dte.trigger("focus");
				}
				dialogo.disable_primary_action();
				try {
					const guardados = Object.fromEntries(propuesta.dtes.filter((d) => d.documento).map((d) => [d.codigo, d.documento]));
					await guardar(leidos, guardados, empresa, (texto) => dialogo.get_primary_btn().text(texto), al_terminar);
					dialogo.hide();
				} finally {
					dialogo.enable_primary_action();
				}
			},
		});
		const $lista = dialogo.fields_dict.lista.$wrapper;
		const fila = (izquierda, derecha) => $(`<div class="row py-2 border-bottom mx-0"><div class="col-md-5 px-0" style="overflow-wrap: anywhere">${izquierda}</div>
			<div class="col-md-7 px-0 pl-md-3">${derecha}</div></div>`).appendTo($lista);
		[...pdfs].sort((a, b) => !!a.codigo - !!b.codigo).forEach((l) => {
			// Siempre como PDF: con otra extensión, el navegador lo abriría como una página de este sitio.
			const direccion = URL.createObjectURL(new Blob([l.archivo], { type: "application/pdf" }));
			direcciones.push(direccion);
			const $fila = fila(
				`<a href="${direccion}" target="_blank" rel="noopener" style="text-decoration: underline">${e(l.archivo.name)}</a>
				<div><span class="indicator-pill no-indicator-dot ${l.codigo ? "gray" : "orange"}">${e(l.motivo)}</span></div>`,
				`<select class="form-control" aria-label="DTE de ${e(l.archivo.name)}"><option value="">Sin DTE</option>${
					propuesta.dtes.map((d) => `<option value="${e(d.codigo)}">${e(d.rotulo)}</option>`).join("")}</select>
				<div class="text-muted small mt-1 dte-detalle"></div>`);
			const decir_detalle = () => {
				const d = propuesta.dtes.find((d) => d.codigo === l.codigo);
				$fila.find(".dte-detalle").text([d && (json_de[d.codigo] || "Ya guardado"), d?.con_pdf && "Ya tiene un PDF: este lo reemplaza"].filter(Boolean).join(" · "));
			};
			l.$dte = $fila.find("select").val(l.codigo || "").on("change", (ev) => { l.codigo = ev.target.value || null; decir_detalle(); decir_sin_pdf(); });
			decir_detalle();
		});
		const sin_pdf = propuesta.dtes.filter((d) => json_de[d.codigo] && !d.con_pdf)
			.map((d) => [d, fila(`${e(json_de[d.codigo])} <div><span class="indicator-pill no-indicator-dot orange">Sin PDF</span></div>`, e(d.rotulo))]);
		const decir_sin_pdf = () => sin_pdf.forEach(([d, $fila]) => $fila.toggle(!pdfs.some((l) => l.codigo === d.codigo)));
		decir_sin_pdf();
		leidos.filter((l) => l.error).forEach((l) => fila(e(l.archivo.name),
			`<span class="indicator-pill red">No se guardará</span> <span class="text-muted">${e(l.error)}</span>`));
		dialogo.onhide = () => direcciones.forEach((d) => URL.revokeObjectURL(d));
		dialogo.show();
	}

	// El PDF que se unió al DTE que no era.
	function pasar_pdf(frm) {
		const dialogo = new frappe.ui.Dialog({
			title: "Pasar el PDF a otro DTE",
			fields: [{ fieldname: "destino", label: "DTE correcto", fieldtype: "Link", options: "Documento Recibido", reqd: 1,
				get_query: () => ({ filters: { empresa: frm.doc.empresa, clase: ["in", ["DTE", "Evento"]], name: ["!=", frm.docname] } }) }],
			primary_action_label: "Pasar",
			async primary_action({ destino }) {
				const valores = { documento: frm.docname, destino };
				let r = await frappe.xcall(`${DEL_PDF}pasar`, valores);
				if (r.situacion === "preguntar") {
					if (!(await confirmar(r.texto))) return;
					r = await frappe.xcall(`${DEL_PDF}pasar`, { ...valores, confirmado: 1 });
				}
				dialogo.hide();
				if (decir(r)) frm.reload_doc();
			},
		});
		dialogo.show();
	}

	// Lo que se dice de un solo archivo. Devuelve si quedó guardado.
	function decir(r) {
		const guardado = ["guardado", "ya_estaba"].includes(r.situacion);
		if (r.texto) frappe.msgprint({ message: e(r.texto), indicator: guardado ? "orange" : "red", title: RESULTADOS[r.situacion][0] });
		else frappe.show_alert({ message: "Documento guardado", indicator: "green" });
		return guardado;
	}

	const recargar = (frm) => () => frm.reload_doc();
	const y_despues = (al_terminar) => (r) => decir(r) && al_terminar();

	const con_sello = (frm) => cuadro({ titulo: "Subir con sello", acepta: ".json",
		al_enviar: ([archivo]) => subir(archivo, { empresa: frm.doc.empresa }).then(y_despues(recargar(frm))) });

	const el_pdf = (titulo, documento, al_terminar) => cuadro({ titulo, acepta: ".pdf",
		al_enviar: ([archivo]) => preguntando("agregar_pdf", archivo, { documento }).then(y_despues(al_terminar)) });

	const agregar_pdf = (frm) => el_pdf("Agregar PDF", frm.docname, recargar(frm));

	// o_papel: si también se acepta un PDF sin su JSON, que la persona dice qué es.
	function adjuntar_dte({ titulo, empresa, compra, o_papel, al_terminar }) {
		cuadro({
			titulo, pide: [{ rotulo: "JSON", acepta: ".json", opcional: o_papel }, { rotulo: "PDF", acepta: ".pdf" }],
			async al_enviar([json, pdf]) {
				if (!json) {
					const del_pdf = await elegir_compra(pdf, empresa, compra);
					return del_pdf.situacion !== "falta_compra" && y_despues(al_terminar)(del_pdf);
				}
				const r = await subir(json, { empresa, compra, pdf });
				if (r.situacion !== "preguntar") return y_despues(al_terminar)(r);
				if (await confirmar(r.texto)) await frappe.xcall(`${METODO}enlazar`, { documento: r.documento, compra });
				al_terminar();
			},
		});
	}

	function adjuntar_pdf(compra, titulo, adjuntos, al_terminar) {
		const opciones = adjuntos.map((f) => ({ value: f.name, label: f.file_name }));
		cuadro({
			titulo, acepta: ".pdf",
			campos: opciones.length
				? [{ fieldname: "adjunto", label: "Archivo", fieldtype: "Select", options: [...opciones, { value: OTRO, label: OTRO }], default: opciones[0].value }]
				: [],
			al_enviar: ([archivo], { adjunto }) =>
				(adjunto && adjunto !== OTRO ? subir_pdf(compra, null, adjunto) : subir_pdf(compra, archivo)).then(y_despues(al_terminar)),
		});
	}

	// El botón de una fila de Conciliación a la que le falta el documento recibido.
	async function subir_el_que_falta({ doctype, documento, accion, empresa }, al_terminar) {
		const titulo = `${accion} de ${documento}`;
		if (doctype !== COMPRA) {
			// El comprobante de liquidación se enlaza solo, por el código que lleva la venta.
			return cuadro({ titulo, acepta: ".json", al_enviar: ([archivo]) => subir(archivo, { empresa }).then(y_despues(al_terminar)) });
		}
		if (accion === "Subir documento") return adjuntar_dte({ titulo, empresa, compra: documento, o_papel: true, al_terminar });
		const { pdf, documento: recibido } = await frappe.xcall(`${METODO}de_la_compra`, { compra: documento });
		if (accion === "Agregar PDF") return el_pdf(titulo, recibido, al_terminar);
		adjuntar_pdf(documento, titulo, pdf, al_terminar);
	}

	async function botones_de_la_compra(frm) {
		if (frm.is_new() || frm.doc.docstatus === 2) return;
		const compra = frm.docname;
		const { botones, pdf, documento } = await frappe.xcall(`${METODO}de_la_compra`, { compra });
		if (frm.docname !== compra) return;
		const acciones = {
			dte: ["DTE del proveedor", "Adjuntar DTE del proveedor", () => adjuntar_dte({ titulo: "Adjuntar DTE del proveedor", empresa: frm.doc.company, compra, al_terminar: recargar(frm) })],
			papel: ["Documento en papel", "Adjuntar documento en papel", () => adjuntar_pdf(compra, "Adjuntar documento en papel", pdf, recargar(frm))],
			exterior: ["Factura del exterior", "Adjuntar factura del exterior", () => adjuntar_pdf(compra, "Adjuntar factura del exterior", pdf, recargar(frm))],
			agregar_pdf: ["PDF del proveedor", "Agregar PDF del proveedor", () => el_pdf("Agregar PDF del proveedor", documento, recargar(frm))],
		};
		botones.forEach((b) => {
			const [corto, completo, accion] = acciones[b];
			// Lo que falta guardar se guarda antes: al terminar se vuelve a leer la compra.
			const guardar_y_seguir = () => (frm.is_dirty() ? frm.save().then(accion) : accion());
			if (botones.length > 1) frm.add_custom_button(corto, guardar_y_seguir, "Adjuntar");
			else frm.add_custom_button(completo, guardar_y_seguir);
		});
	}

	return { subir_varios, con_sello, agregar_pdf, pasar_pdf, subir_el_que_falta, botones_de_la_compra };
})();

// El archivo se carga con dos registros: el evento se registra una sola vez.
if (!erpnext_dte_sv.recibidos_registrado) {
	erpnext_dte_sv.recibidos_registrado = true;
	frappe.ui.form.on("Purchase Invoice", { refresh: (frm) => erpnext_dte_sv.recibidos.botones_de_la_compra(frm) });
}
