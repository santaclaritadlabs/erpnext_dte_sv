// Invalidación de un DTE (ESP-009): lo que la factura muestra, el cuadro «Invalidar DTE» y «Corregir la invalidación».
// Qué se muestra y si el botón aparece lo decide el servidor (erpnext_dte_sv.invalidacion); aquí solo se dibuja.
frappe.provide("erpnext_dte_sv");

const INV = "erpnext_dte_sv.invalidacion";
const INV_TIPO_DOC = "Tipo de documento de identificacion MH";
const inv_esc = (t) => frappe.utils.escape_html(t == null ? "" : String(t));
const inv_fecha_hora = (v) => (v ? frappe.datetime.str_to_user(v) : "");

// Sección de la factura (y del registro DTE del documento): plazo, invalidación en curso o sellada, por qué no y botones.
// titulo: de cuál DTE se habla, si el documento tiene varios.
erpnext_dte_sv.seccion_invalidacion = async function (frm, { doctype, name, dte, grupo, titulo }) {
	const s = await frappe.xcall(`${INV}.de_la_factura`, { doctype, name, dte });
	if (!s) return;
	const lineas = [];
	if (s.invalidar_hasta) lineas.push(__("Invalidar hasta: {0}", [inv_esc(inv_fecha_hora(s.invalidar_hasta))]));
	if (s.evento) {
		const enlace = `<a href="/app/dte/${encodeURIComponent(s.evento)}">${inv_esc(s.situacion || __("Ver la invalidación"))}</a>`;
		lineas.push(__("Invalidación: {0}", [enlace]));
	}
	if (s.por_que_no) lineas.push(inv_esc(s.por_que_no));
	if (lineas.length && titulo) lineas.unshift(`<b>${inv_esc(titulo)}</b>`);
	if (lineas.length) frm.dashboard.add_comment(lineas.join("<br>"), s.por_que_no ? "orange" : "blue", true);
	if (s.acciones.includes("invalidar")) {
		frm.add_custom_button(__("Invalidar DTE"), () => erpnext_dte_sv.cuadro_invalidar(frm, s.dte), grupo);
	}
	if (s.acciones.includes("corregir_nre")) {
		frm.add_custom_button(__("Corregir NRE"), () => erpnext_dte_sv.cuadro_corregir_nre(frm, s.dte), grupo);
	}
	if (s.acciones.includes("imprimir_invalidacion")) {
		frm.add_custom_button(__("Imprimir invalidación"), () => {
			const w = window.open(`/api/method/erpnext_dte_sv.entrega.imprimir?nombre=${encodeURIComponent(s.evento)}`);
			if (!w) frappe.msgprint(__("Permite las ventanas emergentes para imprimir."));
		}, grupo);
	}
};

// Lo que propuso un agente, con los datos de quien aprueba como quien la realiza, si ya están en «Responsables de invalidación».
function inv_propuesta(datos, d) {
	const propios = { realiza_nombre: d.realiza?.nombre, realiza_tipo: d.realiza?.tipo, realiza_numero: d.realiza?.numero };
	return { ...datos, motivo: String(datos.motivo || ""), ...(d.realiza?.nombre ? propios : {}) };
}

function inv_personas(d) {
	return [
		{ fieldtype: "Section Break", label: __("Quién la solicita"),
			description: __("Quién pidió la invalidación. Si fue quien recibió el DTE, sus datos; si fue alguien en su nombre (por ejemplo, su encargado de compras), los de esa persona; si tu empresa encontró el error, los de quien lo pidió dentro de tu empresa (por ejemplo, el contador).") },
		{ fieldname: "solicita_nombre", fieldtype: "Data", label: __("Nombre"), reqd: 1, length: 100, default: d.solicita?.nombre },
		{ fieldtype: "Column Break" },
		{ fieldname: "solicita_tipo", fieldtype: "Link", options: INV_TIPO_DOC, label: __("Tipo de documento"), reqd: 1,
			default: d.solicita?.tipo },
		{ fieldname: "solicita_numero", fieldtype: "Data", label: __("Número de documento"), reqd: 1,
			description: __("DUI y NIT sin guiones."), default: d.solicita?.numero },
		{ fieldtype: "Section Break", label: __("Quién la realiza"),
			description: __("Tus datos como responsable del evento ante el MH.") },
		{ fieldname: "realiza_nombre", fieldtype: "Data", label: __("Nombre"), reqd: 1, length: 100, default: d.realiza?.nombre },
		{ fieldtype: "Column Break" },
		{ fieldname: "realiza_tipo", fieldtype: "Link", options: INV_TIPO_DOC, label: __("Tipo de documento"), reqd: 1,
			default: d.realiza?.tipo || d.tipo_dui },
		{ fieldname: "realiza_numero", fieldtype: "Data", label: __("Número de documento"), reqd: 1, default: d.realiza?.numero },
	];
}

// El cuadro «Invalidar DTE»: motivo, descripción, reemplazo (crear o elegir), quién solicita y quién realiza.
// aprobacion: {datos, enviar} cuando lo abre «Aprobar», con lo que propuso un agente.
erpnext_dte_sv.cuadro_invalidar = async function (frm, nombre, aprobacion) {
	const d = await frappe.xcall(`${INV}.datos_del_cuadro`, { nombre });
	const contraparte = frappe.utils.to_title_case(__(d.contraparte));
	const resumen = [
		d.numero_control ? [__("Número de control"), d.numero_control] : [__("Código de generación"), d.codigo_generacion],
		[__("Fecha"), frappe.datetime.str_to_user(d.fecha)],
		[contraparte, d.cliente], [__("Total"), format_currency(d.total, "USD")], [__("Sello"), d.sello],
		[__("Invalidar hasta"), inv_fecha_hora(d.invalidar_hasta)],
	].map(([a, b]) => `<div><b>${inv_esc(a)}:</b> ${inv_esc(b)}</div>`).join("") +
		(d.aviso ? `<div class="text-warning">${inv_esc(d.aviso)}</div>` : "");
	const motivos_con_reemplazo = JSON.stringify(d.con_reemplazo);
	const con_reemplazo = `eval:${motivos_con_reemplazo}.includes(doc.motivo)`;
	const elegir = `eval:${motivos_con_reemplazo}.includes(doc.motivo) && doc.reemplazo_modo=='elegir'`;
	const cuadro = new frappe.ui.Dialog({
		title: __("Invalidar DTE"),
		size: "large",
		fields: [
			{ fieldtype: "HTML", options: `<div class="small">${resumen}</div>` },
			...(d.advertencia ? [{ fieldtype: "HTML", options: `<div class="alert alert-warning" role="alert">${inv_esc(d.advertencia)}</div>` }] : []),
			{ fieldname: "motivo", fieldtype: "Select", label: __("Motivo"), reqd: 1, options: ["", ...d.motivos],
				onchange: () => cuadro.refresh_dependency(),
				description: d.ayuda_de_motivos },
			{ fieldname: "descripcion", fieldtype: "Small Text", label: __("Descripción"), reqd: 1, length: 200,
				description: __("Qué dato está mal o qué pasó. Ejemplo: El nombre es Juana Pérez, no Juan Pérez. El MH lo lee en el evento.") },
			{ fieldtype: "Section Break", label: __("Factura de reemplazo"), depends_on: con_reemplazo },
			{ fieldname: "reemplazo_modo", fieldtype: "Select", label: __("Reemplazo"), default: "crear",
				options: [{ value: "crear", label: __("Crear la factura de reemplazo") },
					{ value: "elegir", label: __("Elegir una factura ya emitida") }],
				description: __("La factura correcta de esta operación. Con \"Crear\", el conector abre una copia de esta factura para que la corrijas y la valides; la invalidación sale sola cuando la nueva tenga sello."),
				onchange: () => cargar() },
			{ fieldname: "otros_clientes", fieldtype: "Check", label: __("Mostrar facturas de cualquier {0}", [__(d.contraparte)]),
				depends_on: elegir, onchange: () => cargar() },
			{ fieldname: "reemplazo", fieldtype: "Select", label: __("Factura de reemplazo"), depends_on: elegir,
				mandatory_depends_on: elegir, onchange: () => comparar() },
			{ fieldname: "comparacion", fieldtype: "HTML", depends_on: elegir },
			...inv_personas(d),
			{ fieldtype: "Section Break" },
			{ fieldtype: "HTML", options: `<p>${inv_esc(__("Fecha del evento: {0}. Se declara en el período de {1}.", [
				frappe.datetime.str_to_user(d.fecha_evento), d.periodo]))}</p>` },
		],
		primary_action_label: __("Invalidar"),
		primary_action(v) {
			if (d.con_reemplazo.includes(v.motivo) && v.reemplazo_modo === "elegir" && !v.reemplazo) {
				return frappe.msgprint(__("Elige la factura de reemplazo."));
			}
			frappe.confirm(inv_esc(d.confirmacion), () =>
				(aprobacion ? aprobacion.enviar(v) : frappe.xcall(`${INV}.invalidar`, { nombre, solicitud: v })).then((r) => {
					cuadro.hide();
					if (r.borrador) {
						frappe.msgprint(inv_esc(r.aviso));
						frappe.set_route("Form", r.doctype, r.borrador);
					} else {
						frappe.show_alert({ message: __("Invalidación en cola"), indicator: "green" });
						frm.reload_doc();
					}
				}));
		},
	});
	let lista = [];
	async function cargar() {
		if (cuadro.get_value("reemplazo_modo") !== "elegir") return;
		lista = await frappe.xcall(`${INV}.facturas_de_reemplazo`, { nombre, otros_clientes: cuadro.get_value("otros_clientes") ? 1 : 0 });
		cuadro.set_df_property("reemplazo", "options", ["", ...lista.map((f) => ({ value: f.value, label: f.label }))]);
		cuadro.set_df_property("reemplazo", "description", lista.length ? "" : __("No hay facturas que puedan ser el reemplazo."));
	}
	function comparar() {
		const b = lista.find((f) => f.value === cuadro.get_value("reemplazo"));
		const html = !b ? "" : [
			[contraparte, d.cliente, b.cliente],
			[__("Fecha"), frappe.datetime.str_to_user(d.fecha), frappe.datetime.str_to_user(b.fecha)],
			[__("Total"), format_currency(d.total, "USD"), format_currency(b.total, "USD")],
		].map(([a, x, y]) => `<div>${inv_esc(a)}: ${inv_esc(x)} → <b>${inv_esc(y)}</b>${x !== y ? ` <span class="text-warning">${inv_esc(__("distinto"))}</span>` : ""}</div>`).join("");
		cuadro.fields_dict.comparacion.$wrapper.html(html);
	}
	cuadro.show();
	const propuesta = aprobacion ? inv_propuesta(aprobacion.datos, d)
		// Este DTE sobra porque la invalidación de la factura que reemplazaba se descartó: el reemplazo es ella.
		: d.reemplazo_propuesto && { motivo: d.con_reemplazo[0], reemplazo_modo: "elegir", reemplazo: d.reemplazo_propuesto };
	if (propuesta) {
		const { reemplazo, ...demas } = propuesta;
		await cuadro.set_values({ ...demas, otros_clientes: 1 });
		await cargar();
		if (reemplazo) await cuadro.set_value("reemplazo", reemplazo);
	}
};

// «Corregir la invalidación» de una rechazada: mismos datos, mismo código de generación.
erpnext_dte_sv.cuadro_corregir_invalidacion = function (frm, aprobacion) {
	const e = frm.doc;
	const cuadro = new frappe.ui.Dialog({
		title: __("Corregir la invalidación"),
		fields: [
			{ fieldname: "descripcion", fieldtype: "Small Text", label: __("Descripción"), reqd: 1, length: 200,
				default: e.descripcion_invalidacion },
			...(e.factura_reemplazo && e.reemplazo_tipo !== "Delivery Note" ? [{ fieldname: "reemplazo", fieldtype: "Link", options: e.reemplazo_tipo,
				label: __("Factura de reemplazo"), reqd: 1, default: e.factura_reemplazo }] : []),
			...inv_personas({
				solicita: { nombre: e.solicita_nombre, tipo: e.solicita_tipo, numero: e.solicita_numero },
				realiza: { nombre: e.realiza_nombre, tipo: e.realiza_tipo, numero: e.realiza_numero },
			}),
		],
		primary_action_label: __("Enviar de nuevo"),
		primary_action(v) {
			(aprobacion ? aprobacion.enviar(v) : frappe.xcall(`${INV}.corregir`, { codigo: e.name, solicitud: v })).then(() => {
				cuadro.hide();
				frm.reload_doc();
			});
		},
	});
	cuadro.show();
	if (aprobacion) cuadro.set_values({ ...aprobacion.datos, reemplazo: aprobacion.datos.reemplazo || e.factura_reemplazo });
};
