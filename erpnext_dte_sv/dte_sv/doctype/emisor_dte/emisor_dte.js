const CONEXION = "erpnext_dte_sv.conexion";
const NUMERACION = "erpnext_dte_sv.numeracion_botones";
const SUFIJO = { "Pruebas": "", "Producción": "_produccion" };
const ESTADO = { "Pruebas": "estado_pruebas", "Producción": "estado_produccion" };

// Junto a un estado rojo, qué hacer en una frase.
const QUE_HACER = [
	["Credenciales rechazadas", "Cambia la contraseña de la API."],
	["Sin respuesta", "Suele ser temporal. Si sigue, revisa la conexión a internet del servidor y pulsa Probar conexión."],
	["Certificado vencido", "Genera un certificado nuevo en el portal del MH y pulsa Reemplazar certificado."],
	["Petición rechazada", "Es un error del conector: avisa a quien lo mantiene."],
	["Riesgo sin aceptar", "El técnico (System Manager) marca «Acepto este riesgo» o elige otra protección."],
	["Llave externa", "El técnico revisa la llave en el servidor o en el servicio de llaves y pulsa Probar conexión."],
	["Sitio no autorizado", "Si este es el sitio correcto, el técnico (System Manager) pulsa «Autorizar este sitio»."],
];
const AYUDA_ESTADO =
	"Lo que pasó la última vez que el conector se conectó con el MH. Si está en rojo, no se envían documentos hasta corregirlo.";

function color_del_estado(estado) {
	if (!estado || estado === "Sin probar") return "gray";
	return estado.startsWith("Conectado") ? "green" : "red";
}

frappe.ui.form.on("Emisor DTE", {
	setup(frm) {
		// Solo se ofrecen los tipos que esta versión del conector emite.
		frappe
			.xcall("erpnext_dte_sv.dte_sv.doctype.emisor_dte.emisor_dte.tipos_soportados")
			.then((tipos) => (frm.__tipos_soportados = tipos));
		frm.set_query("tipo_documento", "tipos_dte", () => ({
			filters: { name: ["in", frm.__tipos_soportados || []] },
		}));
		["cuenta_iva_retenido", "cuenta_iva_percibido", "cuenta_iva_retenido_proveedores", "cuenta_iva_retenido_no_inscritos",
			"cuenta_renta_retenida"].forEach((campo) =>
			frm.set_query(campo, () => ({ filters: { company: frm.doc.empresa, is_group: 0 } }))
		);
		frm.set_query("quien", "quien_aprueba", (_doc, dt, dn) => ({
			filters: locals[dt][dn].tipo_de_quien === "Role" ? { disabled: 0 } : { enabled: 1, user_type: "System User" },
		}));
		frm.set_query("cuenta_renta_asumida", () => ({
			filters: { company: frm.doc.empresa, is_group: 0, root_type: "Expense" },
		}));
		frm.set_query("cuenta_renta_clientes", () => ({
			filters: { company: frm.doc.empresa, is_group: 0, root_type: "Asset" },
		}));
		frm.set_query("cuenta_propinas", () => ({
			filters: { company: frm.doc.empresa, is_group: 0, root_type: "Liability" },
		}));
		frm.set_query("cuenta_donaciones", () => ({
			filters: { company: frm.doc.empresa, is_group: 0, root_type: "Income" },
		}));
	},
	onload(frm) {
		// Un emisor nuevo viene con la factura y con el ambiente del sitio.
		if (frm.is_new() && !(frm.doc.tipos_dte || []).length) {
			frappe.xcall("erpnext_dte_sv.dte_sv.doctype.emisor_dte.emisor_dte.valores_propuestos").then((v) => {
				v.tipos_dte.forEach((f) => frm.add_child("tipos_dte", f));
				frm.refresh_field("tipos_dte");
				frm.__antes.ambiente = v.ambiente;
				if (v.ambiente) frm.set_value("ambiente", v.ambiente);
				frm.set_df_property("ambiente", "read_only", v.ambiente_fijo ? 1 : 0);
			});
		}
		frappe.realtime.off("dte_prueba_conexion");
		frappe.realtime.on("dte_prueba_conexion", (r) => {
			if (r.empresa !== frm.doc.name) return;
			const filas = r.pasos
				.map((p) => `<li>${p.ok ? "✓" : "✗"} ${frappe.utils.escape_html(p.paso)}${
					p.texto ? `<br>${frappe.utils.escape_html(p.texto)}` : ""}</li>`)
				.join("");
			const ok = r.pasos.every((p) => p.ok);
			frappe.msgprint({
				title: `Probar conexión: ${r.ambiente}`,
				message: `<ul class="list-unstyled">${filas}</ul>`,
				indicator: ok ? "green" : "red",
			});
			frm.reload_doc();
		});
	},
	refresh(frm) {
		if (frm.doc.__onload?.que_se_aprueba) {
			frm.fields_dict.quien_aprueba.grid.update_docfield_property("que", "options", frm.doc.__onload.que_se_aprueba);
		}
		frm.__antes = { ambiente: frm.doc.ambiente, activo: frm.doc.activo };
		["Pruebas", "Producción"].forEach((ambiente) => {
			const estado = frm.doc[ESTADO[ambiente]];
			if (estado && frm.doc.ambiente === ambiente) frm.dashboard.add_indicator(`${ambiente}: ${estado}`, color_del_estado(estado));
			const que_hacer = QUE_HACER.find(([inicio]) => (estado || "").startsWith(inicio));
			frm.set_df_property(ESTADO[ambiente], "description", que_hacer ? que_hacer[1] : AYUDA_ESTADO);
		});
		const onload = frm.doc.__onload || {};
		if (frm.fields_dict.formato_mh && onload.formato_mh) frm.fields_dict.formato_mh.$wrapper.html(onload.formato_mh);
		["aviso_sin_copia", "aviso_contingencia"].forEach((campo) => {
			if (!frm.fields_dict[campo] || !onload[campo]) return;
			frm.fields_dict[campo].$wrapper.html(
				`<div class="alert alert-warning">${frappe.utils.escape_html(onload[campo])}</div>`);
		});
		const aviso = frm.doc.__onload && frm.doc.__onload.aviso_vencimiento;
		if (aviso) frm.dashboard.set_headline_alert(frappe.utils.escape_html(aviso), "orange");
		if (frm.is_new()) return;
		frm.set_df_property("ambiente", "read_only", onload.ambiente_fijo ? 1 : 0);

		botones_de_credenciales(frm);
		frm.set_df_property("numeracion", "read_only", onload.numeracion_fija ? 1 : 0);
		dte_series(frm);
		const hay_credenciales = frm.doc.certificado_cargado || frm.doc.certificado_cargado_produccion ||
			frm.doc.contrasena_api || frm.doc.contrasena_api_produccion;
		if (!frm.is_new() && hay_credenciales && frappe.user.has_role("System Manager")) {
			frm.add_custom_button("Descartar credenciales guardadas", () => {
				frappe.confirm(
					"Se borran la contraseña de la API, el certificado y la contraseña de la llave del MH de " +
						`${frappe.utils.escape_html(frm.doc.empresa)}, en los dos ambientes. Úsalo solo si la llave ` +
						"con que se cifraron se perdió para siempre (DTE-LLAVE-04): después hay que volver a cargarlos. " +
						"¿Descartar las credenciales?",
					() => frappe.xcall(`${CONEXION}.descartar_credenciales`, { empresa: frm.doc.name }).then(() => frm.reload_doc())
				);
			});
		}
		dte_parte_c(frm);
		dte_parte_d(frm);
		const actual = frm.doc.__onload && frm.doc.__onload.sitio_actual;
		if (actual && actual !== frm.doc.sitio_autorizado && frm.doc.ambiente && frappe.user.has_role("System Manager")) {
			frm.add_custom_button("Autorizar este sitio", () => {
				frappe.confirm(
					`El sitio <b>${frappe.utils.escape_html(frappe.boot.sitename)}</b> enviará al MH los documentos de ` +
						`${frappe.utils.escape_html(frm.doc.empresa)}, en ${frm.doc.ambiente}. Autorízalo solo si ` +
						"reemplaza al sitio anterior: si los dos funcionan, los dos envían. ¿Autorizar este sitio?",
					() => frappe.xcall(`${CONEXION}.autorizar_sitio`, { empresa: frm.doc.name }).then(() => frm.reload_doc())
				);
			});
		}
	},
	// Los botones de «Estado del conector» llegan aquí.
	cambiar_api: (frm) => cambiar_credencial(frm, "cambiar_api", frm.doc.ambiente),
	reemplazar_certificado: (frm) => cambiar_credencial(frm, "reemplazar_certificado", frm.doc.ambiente),
	verificar_dia(frm) {
		if (!frm.doc.verificar_dia || frm.is_new()) return;
		frappe.xcall("erpnext_dte_sv.bitacora.hash_del_dia", { empresa: frm.doc.name, dia: frm.doc.verificar_dia })
			.then((r) => {
				const filas = Object.entries(r).map(([cadena, [n, h]]) =>
					`<tr><td>${frappe.utils.escape_html(cadena)}</td><td>${n}</td><td style="word-break:break-all">${h}</td></tr>`);
				frm.fields_dict.bitacora_html.$wrapper.html(`<table class="table table-bordered"><tr><th>Cadena</th>` +
					`<th>Número</th><th>Hash SHA-256 de la última línea del día</th></tr>${filas.join("")}</table>`);
			});
	},
	validate(frm) {
		// Los dos cambios con más consecuencias se confirman. El servidor exige la misma confirmación para pasar a Producción y
		// para desactivar (DTE-EMISOR-01 y 02), también por la API.
		const antes = frm.__antes;
		let mensaje = null;
		if (frm.doc.ambiente && frm.doc.ambiente !== antes.ambiente) {
			mensaje = frm.doc.ambiente === "Producción"
				? "Los DTE de este sitio tendrán validez tributaria. "
				: "Los DTE de este sitio serán de prueba, sin validez tributaria. ";
			mensaje += `Desde la primera factura, el sitio se queda en ${frm.doc.ambiente}. ¿Confirmas el ambiente?`;
		} else if (antes.activo && !frm.doc.activo) {
			mensaje = `Si desactivas la facturación electrónica de ${frm.doc.empresa}, sus ventas de caja dejarán de generar DTE. Hazlo solo si la empresa ya no está obligada a emitir.`;
		}
		if (!mensaje) return;
		return new Promise((resolve) => {
			frappe.confirm(
				mensaje,
				() => {
					frm.doc.confirmar_cambio = 1;
					resolve();
				},
				() => {
					frappe.validated = false;
					resolve();
				}
			);
		});
	},
});

// Sección «Correlativo»: el último número usado de cada serie del año. Antes de usarla, pregunta si otro sistema ya numeró.
async function dte_series(frm) {
	const series = await frappe.xcall(`${NUMERACION}.series`, { empresa: frm.doc.empresa, numeracion: frm.doc.numeracion });
	const e = frappe.utils.escape_html;
	const con_establecimiento = series.some((s) => s.establecimiento);
	const $tabla = $(`<table class="table table-bordered"><thead><tr>${con_establecimiento ? "<th>Establecimiento</th>" : ""}<th>Último número usado en el año</th></tr></thead><tbody></tbody></table>`);
	series.forEach((s) => {
		const pregunta = `¿Ya usó números de control en ${s.ejercicio} en otro sistema?`;
		const $fila = $(`<tr>${con_establecimiento ? `<td>${e(s.codigo_mh)}</td>` : ""}
			<td>${s.falta_respuesta ? pregunta : s.ultimo}${s.detenida ? ` · <a href="${frappe.utils.get_form_link("Correlativo DTE", s.nombre)}">Numeración detenida</a>` : ""} </td></tr>`)
			.appendTo($tabla.find("tbody"));
		const de = [s.ambiente, s.codigo_mh].filter(Boolean).join(", ");
		const boton = (texto, para, accion) =>
			$(`<button type="button" class="btn btn-default btn-xs mr-1" aria-label="${e(`${para} de ${de}`)}">${texto}</button>`)
				.on("click", accion)
				.appendTo($fila.find("td").last());
		if (s.falta_respuesta) {
			if (!s.se_corrige) return;
			boton("Sí", pregunta, () => dte_punto_de_partida(frm, s, de));
			boton("No", pregunta, () => dte_fijar_punto_de_partida(frm, s, 0));
			return;
		}
		if (s.se_corrige) boton("Cambiar", "Cambiar el último número usado", () => dte_punto_de_partida(frm, s, de));
		if (s.se_detiene) boton("Detener numeración", "Detener numeración", () => dte_detener_serie(frm, s, de));
	});
	frm.fields_dict.series_html.$wrapper.empty().append(series.length ? $tabla : "");
}

function dte_detener_serie(frm, { establecimiento, ambiente }, de) {
	frappe.confirm(`No saldrá ningún DTE de ${frappe.utils.escape_html(de)} hasta reanudar la numeración. ¿Detenerla?`, async () => {
		await frappe.xcall(`${NUMERACION}.detener`, { empresa: frm.doc.empresa, establecimiento, ambiente });
		dte_series(frm);
	});
}

async function dte_fijar_punto_de_partida(frm, { establecimiento, ambiente }, ultimo) {
	await frappe.xcall(`${NUMERACION}.fijar_punto_de_partida`, { empresa: frm.doc.empresa, establecimiento, ambiente, ultimo });
	dte_series(frm);
}

function dte_punto_de_partida(frm, serie, de) {
	const d = new frappe.ui.Dialog({
		title: `Último número usado · ${de}`,
		fields: [{ fieldname: "ultimo", fieldtype: "Int", default: serie.ultimo || null, reqd: 1,
			label: "Número de control más alto que emitió este año el sistema anterior, entre todos los tipos de DTE" }],
		primary_action_label: "Guardar",
		async primary_action({ ultimo }) {
			await dte_fijar_punto_de_partida(frm, serie, ultimo);
			d.hide();
		},
	});
	d.show();
}

const CAMPOS_QUE_CAMBIAN = {
	cambiar_api: {
		titulo: "Cambiar contraseña de la API",
		junto_a: "contrasena_api",
		pide: [["contrasena_api", "Password", "Contraseña nueva de la API"]],
	},
	cambiar_llave: {
		titulo: "Cambiar contraseña de la llave",
		junto_a: "contrasena_llave",
		pide: [["contrasena_llave", "Password", "Contraseña nueva de la llave"]],
	},
	reemplazar_certificado: {
		titulo: "Reemplazar certificado",
		junto_a: "certificado_cargado",
		pide: [["certificado_archivo", "Attach", "Certificado (.crt)"], ["contrasena_llave", "Password", "Contraseña de su llave"]],
	},
};

// Una credencial guardada se cambia con su botón; la que falta se escribe en su campo.
function botones_de_credenciales(frm) {
	frm.$wrapper.find(".dte-credencial").remove();
	const boton = (campo, texto, accion) =>
		$(`<button type="button" class="btn btn-default btn-xs mb-3 dte-credencial">${texto}</button>`)
			.on("click", accion)
			.appendTo(frm.fields_dict[campo].$wrapper);
	Object.entries(SUFIJO).forEach(([ambiente, s]) => {
		const cargado = !!frm.doc["certificado_cargado" + s];
		frm.set_df_property("contrasena_api" + s, "read_only", frm.doc["contrasena_api" + s] ? 1 : 0);
		frm.set_df_property("contrasena_llave" + s, "read_only", cargado ? 1 : 0);
		frm.toggle_display("certificado_archivo" + s, !cargado);
		if (!frm.perm[0].write) return;
		Object.entries(CAMPOS_QUE_CAMBIAN).forEach(([accion, { titulo, junto_a }]) => {
			if (accion === "cambiar_api" ? frm.doc["contrasena_api" + s] : cargado) {
				boton(junto_a + s, titulo, () => cambiar_credencial(frm, accion, ambiente));
			}
		});
		if (cargado || frm.doc["contrasena_api" + s]) boton(ESTADO[ambiente], "Probar conexión", () => probar_conexion(frm, ambiente));
	});
}

function probar_conexion(frm, ambiente) {
	frappe.xcall(`${CONEXION}.probar_conexion`, { empresa: frm.doc.name, ambiente });
	frappe.show_alert({ message: "Probando…", indicator: "blue" });
}

// Guarda por el mismo camino que el formulario: las mismas validaciones, cifrado y permisos.
function guardar_credencial(frm, ambiente, valores) {
	Object.entries(valores).forEach(([campo, valor]) => {
		frm.doc[campo + SUFIJO[ambiente]] = valor;
	});
	frm.dirty();
	return frm.save().catch((error) => {
		frm.reload_doc();
		throw error;
	});
}

// El servidor pregunta al MH y guarda la contraseña si la acepta. Sin respuesta del MH, decide la persona.
function comprobar_contrasena(frm, d, ambiente, password, guardar) {
	const $boton = d.get_primary_btn().text("Comprobando…");
	const de_nuevo = () => {
		$boton.text("Guardar");
		d.enable_primary_action();
	};
	frappe.realtime.off("dte_contrasena_api");
	frappe.realtime.on("dte_contrasena_api", ({ empresa, ambiente: probado, resultado, texto }) => {
		if (empresa !== frm.doc.name || probado !== ambiente) return;
		frappe.realtime.off("dte_contrasena_api");
		if (resultado === "guardada") {
			d.hide();
			frm.reload_doc();
			frappe.show_alert({ message: "El MH aceptó la contraseña nueva", indicator: "green" });
			return;
		}
		de_nuevo();
		if (resultado === "sin comprobar") frappe.confirm(texto, guardar);
		else frappe.msgprint({ title: "Contraseña de la API", message: frappe.utils.escape_html(texto), indicator: "red" });
	});
	frappe.xcall(`${CONEXION}.cambiar_contrasena_api`, { empresa: frm.doc.name, ambiente, password }).catch(de_nuevo);
}

function cambiar_credencial(frm, accion, ambiente) {
	if (frm.is_dirty()) {
		frappe.show_alert({ message: "Guarda primero los otros cambios.", indicator: "orange" });
		return;
	}
	const { titulo, pide } = CAMPOS_QUE_CAMBIAN[accion];
	let guardado = false;
	const d = new frappe.ui.Dialog({
		title: `${titulo} · ${ambiente}`,
		fields: pide.map(([fieldname, fieldtype, label]) => ({ fieldname, fieldtype, label, reqd: 1, no_strength_indicator: 1,
			// La contraseña que el navegador recuerda es la de ERPNext, no la del MH.
			autocomplete: "new-password" })),
		primary_action_label: "Guardar",
		primary_action(valores) {
			d.disable_primary_action();
			const guardar = () => guardar_credencial(frm, ambiente, valores)
				.then(() => {
					guardado = true;
					d.hide();
				})
				.catch(() => d.enable_primary_action());
			if (accion === "cambiar_api") comprobar_contrasena(frm, d, ambiente, valores.contrasena_api, guardar);
			else guardar();
		},
		// Al guardar, el servidor borra el archivo. Si se cierra sin guardar, la llave privada tampoco queda en el sitio.
		on_hide() {
			const archivo = d.get_value("certificado_archivo");
			if (guardado || !archivo) return;
			frappe.db.get_list("File", { filters: { file_url: archivo }, pluck: "name" })
				.then((nombres) => nombres.forEach((nombre) => frappe.db.delete_doc("File", nombre)));
		},
	});
	d.show();
}

// Parte (c): copia externa y bitácora.
function dte_parte_c(frm) {
	const tecnico = frappe.user.has_role("System Manager");
	const admin = tecnico || frappe.user.has_role("Administrador DTE");
	if (!admin) return;
	frm.add_custom_button("Verificar bitácora", () =>
		frappe.xcall("erpnext_dte_sv.verificacion.verificar_bitacora", { empresa: frm.doc.name }).then((texto) =>
			frappe.show_alert({ message: texto, indicator: "blue" }, 8)), "Archivo y bitácora");
	const probar = (titulo, metodo, datos) => frappe.xcall(metodo, { empresa: frm.doc.name, ...datos })
		.then((r) => frappe.msgprint({ title: titulo, message: frappe.utils.escape_html(r.texto), indicator: r.ok ? "green" : "red" }));
	// Un sitio sin autorizar no envía correos ni usa la nube.
	if (frm.doc.sitio_autorizado !== frm.doc.__onload?.sitio_actual) return;
	if (tecnico && frm.doc.copia_correo) {
		frm.add_custom_button("Probar correo", () =>
			probar("Probar correo", "erpnext_dte_sv.respaldo_correo.probar", { correo: frm.doc.correo_respaldo }), "Archivo y bitácora");
	}
	if (frm.doc.copia_nube) {
		frm.add_custom_button("Probar archivo", () => {
			const typed = tecnico ? { s3_endpoint: frm.doc.s3_endpoint, s3_region: frm.doc.s3_region,
				s3_bucket: frm.doc.s3_bucket, s3_id: frm.doc.s3_id, s3_secreto: frm.doc.s3_secreto } : {};
			probar("Probar archivo", "erpnext_dte_sv.conservacion.probar_archivo", { typed });
		}, "Archivo y bitácora");
		if (tecnico) {
			frm.add_custom_button("Copiar pendientes ahora", () =>
				frappe.xcall("erpnext_dte_sv.conservacion.copiar_pendientes_ahora", { empresa: frm.doc.name })
					.then((r) => frappe.show_alert({ message: r || "Copia en cola", indicator: "blue" })), "Archivo y bitácora");
		}
	}
}

// Parte (d): contingencia.
function dte_parte_d(frm) {
	const admin = frappe.user.has_role(["System Manager", "Administrador DTE"]);
	if (!admin) return;
	const M = "erpnext_dte_sv.contingencia_botones";
	const e = frappe.utils.escape_html;
	frappe.xcall(`${M}.resumen_emisor`, { empresa: frm.doc.name }).then((r) => {
		const avisos = [];
		if (r.sin_revision) avisos.push(e(r.sin_revision));
		if (r.sin_responsable.length) {
			avisos.push(`Establecimientos sin responsable del evento de contingencia: ${r.sin_responsable.map((n) =>
				`<a href="/app/establecimiento-dte/${encodeURIComponent(n)}">${e(n)}</a>`).join(", ")}.`);
		}
		r.abiertas.forEach((c) => avisos.push(`<a href="/app/contingencia-dte/${encodeURIComponent(c.name)}">${e(c.name)}</a>` +
			` · ${e(c.estado)}: ${e(c.situacion || "")}`));
		if (avisos.length) frm.dashboard.set_headline_alert(avisos.join("<br>"), "orange");
		const activa = r.abiertas.find((c) => c.estado === "Activa");
		if (!activa && frm.doc.ambiente && !frm.doc.__onload?.mezclado) {
			frm.add_custom_button("Iniciar contingencia", () => {
				const d = new frappe.ui.Dialog({
					title: "Iniciar contingencia",
					fields: [
						{ fieldname: "tipo", fieldtype: "Select", label: "Tipo de contingencia", reqd: 1,
							options: r.tipos.join("\n"),
							description: "Por qué la empresa no podrá transmitir. Queda fijo durante la contingencia." },
						{ fieldname: "motivo", fieldtype: "Small Text", label: "Motivo",
							depends_on: "eval:(doc.tipo||'').startsWith('5')", mandatory_depends_on: "eval:(doc.tipo||'').startsWith('5')",
							description: "Solo para «Otro»: qué pasó, hasta 500 caracteres." },
						{ fieldname: "hasta", fieldtype: "Datetime", label: "Hasta",
							description: "Opcional. Después de esta hora termina sola, en cuanto el MH responde. Vacío: la termina usted con «Terminar contingencia»." },
					],
					primary_action_label: "Iniciar",
					primary_action(v) {
						frappe.xcall(`${M}.iniciar_contingencia`, { empresa: frm.doc.name, tipo: parseInt(v.tipo, 10),
							motivo: v.motivo, hasta: v.hasta }).then(() => { d.hide(); frm.reload_doc(); });
					},
				});
				d.show();
			}, "Contingencia");
		} else if (activa?.como === "Manual") {
			erpnext_dte_sv.boton_terminar_contingencia(frm, activa.name, "Contingencia");
		}
	});
}
