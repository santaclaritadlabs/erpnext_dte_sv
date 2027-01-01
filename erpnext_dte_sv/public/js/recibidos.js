// Subir lo que entregó un proveedor, desde «Documentos recibidos» o desde su factura de compra. Qué pasa con cada archivo lo decide el
// servidor (erpnext_dte_sv.recibidos).
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.recibidos = (() => {
	const METODO = "erpnext_dte_sv.recibidos.";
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
		const r = await fetch(`/api/method/${METODO}${metodo}`, {
			method: "POST", body: cuerpo, headers: { Accept: "application/json", "X-Frappe-CSRF-Token": frappe.csrf_token },
		});
		const respuesta = await r.json().catch(() => ({}));
		if (r.ok) return respuesta.message;
		const [primero] = JSON.parse(respuesta._server_messages || "[]");
		return { situacion: "rechazado", texto: primero ? frappe.utils.html2text(JSON.parse(primero).message) : "El servidor no pudo guardarlo." };
	}

	const confirmar = (texto) => new Promise((si) => frappe.confirm(e(texto), () => si(true), () => si(false)));

	// El JSON de un DTE o de un evento. Si ese código ya está guardado con otros datos, la persona decide si lo reemplaza.
	async function subir(archivo, valores) {
		const r = await enviar("subir", archivo, valores);
		if (r.situacion !== "otros_datos") return r;
		if (await confirmar(r.texto)) return enviar("subir", archivo, { ...valores, reemplazar: 1 });
		return { situacion: "ya_estaba", documento: r.documento };
	}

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
				// El JSON primero: su PDF se une a él.
				const en_orden = archivos.sort((a, b) => /\.pdf$/i.test(a.name) - /\.pdf$/i.test(b.name));
				const resultados = [];
				for (const archivo of en_orden) {
					decir_avance(`Subiendo ${resultados.length + 1} de ${en_orden.length}`);
					resultados.push({ archivo, ...(await subir(archivo, { empresa })) });
				}
				mostrar(resultados, empresa, al_terminar);
			},
		});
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
		al_enviar: ([archivo]) => enviar("agregar_pdf", archivo, { documento }).then(y_despues(al_terminar)) });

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

	return { subir_varios, con_sello, agregar_pdf, subir_el_que_falta, botones_de_la_compra };
})();

// El archivo se carga con dos registros: el evento se registra una sola vez.
if (!erpnext_dte_sv.recibidos_registrado) {
	erpnext_dte_sv.recibidos_registrado = true;
	frappe.ui.form.on("Purchase Invoice", { refresh: (frm) => erpnext_dte_sv.recibidos.botones_de_la_compra(frm) });
}
