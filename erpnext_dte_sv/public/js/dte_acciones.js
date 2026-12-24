// Botones del DTE para su documento de origen y para el registro DTE (RNF-098: cada botón una sola acción, solo cuando aplica).
// Qué acciones aplican lo decide el servidor (reglas/acciones.py); aquí solo se dibujan.
frappe.provide("erpnext_dte_sv");

erpnext_dte_sv.botones_del_dte = function (frm, { nombre, acciones, correo, grupo }) {
	const llamar = (metodo, args, aviso) =>
		frappe.xcall(`erpnext_dte_sv.${metodo}`, args).then((r) => {
			if (aviso) frappe.show_alert({ message: aviso(r), indicator: "green" });
			frm.reload_doc();
		});
	const abrir = (metodo) => {
		const w = window.open(`/api/method/erpnext_dte_sv.${metodo}?nombre=${encodeURIComponent(nombre)}`);
		if (!w) frappe.msgprint(__("Permite las ventanas emergentes para imprimir el DTE."));
	};
	const botones = {
		imprimir: [["Delivery Note", "Stock Entry"].includes(frm.doctype) ? __("Imprimir NRE") : __("Imprimir DTE"), () => abrir("entrega.imprimir")],
		reenviar: [__("Reenviar DTE por correo"), () =>
			frappe.prompt(
				{ fieldname: "correo", fieldtype: "Data", options: "Email", label: __("Correo"), default: correo || "", reqd: 1 },
				(v) => llamar("entrega.reenviar", { nombre, correo: v.correo }, (a) => __("DTE en cola para {0}", [a])),
				__("Reenviar DTE por correo"), __("Enviar"))],
		emitir_ahora: [__("Emitir DTE ahora"), () =>
			llamar("emision.emitir_ahora", { nombre }, () => __("DTE en cola para emitir"))],
		consultar: [__("Consultar DTE en el MH"), () => llamar("emision.consultar_en_el_mh", { nombre })],
		enviar_evento: [__("Enviar de nuevo el evento"), () =>
			frappe.confirm(
				__("Se vuelve a armar el evento con los datos corregidos y el mismo código de generación. ¿Enviarlo?"),
				() => llamar("contingencia_botones.enviar_evento_de_nuevo", { evento: nombre }))],
		regenerar: [__("Regenerar representación gráfica"), () =>
			frappe.prompt(
				{ fieldname: "motivo", fieldtype: "Small Text", label: __("Motivo"), reqd: 1,
					description: __("Qué dato mostró mal la representación. Queda en la bitácora; el PDF anterior se conserva.") },
				(v) => llamar("entrega.regenerar", { nombre, motivo: v.motivo }, () => __("Representación gráfica regenerada")),
				__("Regenerar representación gráfica"), __("Regenerar")), __("Representación gráfica")],
		corregir_invalidacion: [__("Corregir la invalidación"), () => erpnext_dte_sv.cuadro_corregir_invalidacion(frm)],
		descartar_invalidacion: [__("Descartar la invalidación"), async () =>
			frappe.confirm(frappe.utils.escape_html(await frappe.xcall("erpnext_dte_sv.invalidacion.confirmar_descarte", { codigo: nombre })),
				() => llamar("invalidacion.descartar", { codigo: nombre }))],
		imprimir_invalidacion: [__("Imprimir invalidación"), () => abrir("entrega.imprimir")],
		reenviar_invalidacion: [__("Reenviar invalidación por correo"), () =>
			frappe.prompt(
				{ fieldname: "correo", fieldtype: "Data", options: "Email", label: __("Correo"), default: correo || "", reqd: 1 },
				(v) => llamar("entrega.reenviar", { nombre, correo: v.correo }, (a) => __("Invalidación en cola para {0}", [a])),
				__("Reenviar invalidación por correo"), __("Enviar"))],
	};
	(acciones || []).forEach((a) => {
		const [rotulo, accion, grupo_propio] = botones[a];
		frm.add_custom_button(rotulo, accion, grupo_propio || grupo);
	});
};

// Los botones del DTE en su documento de origen: una factura o una liquidación a un mandante.
const DTE_GRUPO = "DTE";
// El registro DTE tiene además las acciones sobre la representación gráfica y los eventos.
const DTE_EN_EL_DOCUMENTO = ["imprimir", "reenviar", "emitir_ahora", "consultar"];

erpnext_dte_sv.botones_del_documento = async function (frm) {
	if (frm.doc.docstatus === 0 || !frm.doc.dte) return;
	frappe.realtime.doc_subscribe(frm.doctype, frm.docname); // el formulario de Frappe no lo hace si se abren dos en un segundo
	const todos = await frappe.xcall("erpnext_dte_sv.entrega.del_documento", { doctype: frm.doc.doctype, name: frm.doc.name });
	const varios = todos.length > 1;
	if (frm.fields_dict.dte_lista) {
		dte_marcar(frm, "__dte_varios", varios);
		if (varios) frm.get_field("dte_lista").html(dte_tabla(todos));
		frm.refresh_field("dte_lista");
	}
	if (todos.some((d) => ["Transmitiendo", "Procesado", "Contingencia"].includes(d.estado))) {
		// Se cancela solo un DTE que el MH no tiene: con sello se invalida («Invalidar DTE»); en camino, se espera.
		frm.page.clear_secondary_action();
	}
	// Una entrega corregida tiene dos notas: los botones de cada una van en su grupo y su franja dice cuál es.
	todos.forEach((d, i) => {
		d.otra_del_tipo = todos.findIndex((o) => o.sigla === d.sigla) !== i;
		d.titulo = todos.filter((o) => o.sigla === d.sigla).length > 1
			? `${d.tipo} ${d.numero_control || d.name} (${d.estado.toLowerCase()})` : d.tipo;
	});
	todos.forEach((d) => dte_botones_de(frm, d, varios));
};

function dte_botones_de(frm, d, varios) {
	const grupo = !varios ? DTE_GRUPO : d.otra_del_tipo ? `${d.sigla} (${d.estado.toLowerCase()})` : d.sigla;
	const roles = frappe.user_roles;
	const admin = roles.includes("System Manager") || roles.includes("Administrador DTE");
	if (admin) frm.add_custom_button(__("Ver DTE"), () => frappe.set_route("Form", "DTE", d.name), grupo);
	if (d.estado === "Contingencia") {
		frm.dashboard.set_headline(__("DTE emitido en contingencia, sin sello todavía: {0}", [frappe.utils.escape_html(
			d.etapa_contingencia || "")]));
	}
	erpnext_dte_sv.botones_del_dte(frm, { nombre: d.name, correo: d.correo_receptor, grupo,
		acciones: (d.acciones || []).filter((a) => DTE_EN_EL_DOCUMENTO.includes(a)) });
	erpnext_dte_sv.seccion_invalidacion(frm, { doctype: frm.doc.doctype, name: frm.doc.name, dte: d.name, grupo,
		titulo: varios ? d.titulo : "" });
}

// Los DTE de un documento que da más de uno, el principal primero. Una sola columna: la tabla va en un tercio del formulario.
function dte_tabla(todos) {
	const esc = (t) => frappe.utils.escape_html(t || "");
	const filas = todos.map((d) => `<tr><td>${esc(d.tipo)}<br>${esc(d.numero_control || d.name)}<br>
		<strong>${esc(d.estado)}</strong><br>${esc(d.situacion)}</td></tr>`);
	return dte_tabla_html([__("DTE de este documento")], filas);
}

function dte_tabla_html(columnas, filas) {
	return `<div class="table-responsive"><table class="table table-bordered"><thead><tr>${columnas
		.map((c) => `<th scope="col">${c}</th>`).join("")}</tr></thead><tbody>${filas.join("")}</tbody></table></div>`;
}

// El servidor avisa cada cambio de un DTE; varios seguidos recargan una sola vez. El archivo se carga con varios formularios.
if (!erpnext_dte_sv.dte_registrado) {
	erpnext_dte_sv.dte_registrado = true;
	const recargar = frappe.utils.debounce((doctype, docname) => {
		// En el punto de venta la venta también es cur_frm, y lo que alguien escribe sin guardar no se pierde.
		const abierto = frappe.get_route()[0] === "Form" && cur_frm?.doctype === doctype && cur_frm.docname === docname;
		if (abierto && !cur_frm.is_dirty()) cur_frm.reload_doc();
	}, 500);
	frappe.realtime.on("dte_actualizado", ({ doctype, docname }) => {
		if (cur_frm?.doctype === doctype && cur_frm.docname === docname) recargar(doctype, docname);
	});
}

// El mismo botón en el Emisor DTE y en la Contingencia DTE.
erpnext_dte_sv.boton_terminar_contingencia = function (frm, nombre, grupo) {
	frm.add_custom_button("Terminar contingencia", () =>
		frappe.confirm("Los DTE emitidos en contingencia se informarán al MH con el evento y los lotes. ¿Terminarla?",
			() => frappe.xcall("erpnext_dte_sv.contingencia_botones.terminar_contingencia", { nombre }).then(() => frm.reload_doc())),
	grupo);
};
