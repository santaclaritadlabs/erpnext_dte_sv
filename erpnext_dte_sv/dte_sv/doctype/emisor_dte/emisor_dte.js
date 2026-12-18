const CONEXION = "erpnext_dte_sv.conexion";
const SUFIJO = { "Pruebas": "", "Producción": "_produccion" };
const ESTADO = { "Pruebas": "estado_pruebas", "Producción": "estado_produccion" };

// Junto a un estado rojo, qué hacer en una frase.
const QUE_HACER = [
	["Credenciales rechazadas", "Escribe la contraseña de la API correcta de este ambiente, guarda y pulsa Probar conexión."],
	["Sin respuesta", "Suele ser temporal. Si sigue, revisa la conexión a internet del servidor y pulsa Probar conexión."],
	["Certificado vencido", "Genera un certificado nuevo en el portal del MH y cárgalo aquí."],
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
	onload(frm) {
		// Un emisor nuevo viene con la factura desde el documento que usa el sitio para las ventas de caja.
		if (frm.is_new() && !(frm.doc.tipos_dte || []).length) {
			frappe.xcall("erpnext_dte_sv.dte_sv.doctype.emisor_dte.emisor_dte.filas_propuestas").then((filas) => {
				filas.forEach((f) => frm.add_child("tipos_dte", f));
				frm.refresh_field("tipos_dte");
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
		frm.__antes = { ambiente: frm.doc.ambiente, activo: frm.doc.activo };
		["Pruebas", "Producción"].forEach((ambiente) => {
			const s = SUFIJO[ambiente];
			frm.set_df_property(
				"certificado_archivo" + s,
				"label",
				frm.doc["certificado_cargado" + s] ? "Reemplazar certificado" : "Certificado de firma"
			);
			const seccion = ambiente === "Pruebas" ? "seccion_pruebas" : "seccion_produccion";
			const etiqueta = `Credenciales de ${ambiente.toLowerCase()}`;
			frm.set_df_property(seccion, "label", frm.doc.ambiente === ambiente ? `${etiqueta} · En uso` : etiqueta);
			const estado = frm.doc[ESTADO[ambiente]];
			if (estado) frm.dashboard.add_indicator(`${ambiente}: ${estado}`, color_del_estado(estado));
			const que_hacer = QUE_HACER.find(([inicio]) => (estado || "").startsWith(inicio));
			frm.set_df_property(ESTADO[ambiente], "description", que_hacer ? que_hacer[1] : AYUDA_ESTADO);
		});
		const aviso = frm.doc.__onload && frm.doc.__onload.aviso_vencimiento;
		if (aviso) frm.dashboard.set_headline_alert(frappe.utils.escape_html(aviso), "orange");
		if (frm.is_new()) return;

		if (frappe.user.has_role(["System Manager", "Administrador DTE"])) {
			frm.add_custom_button("Probar conexión", () => {
				frappe.prompt(
					{
						fieldname: "ambiente",
						fieldtype: "Select",
						label: "Ambiente que se prueba",
						options: "Pruebas\nProducción",
						default: frm.doc.ambiente,
						description: "Puedes probar las credenciales de producción antes de cambiar el Ambiente.",
					},
					(v) => {
						frappe.xcall(`${CONEXION}.probar_conexion`, { empresa: frm.doc.name, ambiente: v.ambiente });
						frappe.show_alert({ message: "Probando…", indicator: "blue" });
					},
					"Probar conexión con el MH",
					"Probar"
				);
			});
		}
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
		const actual = frm.doc.__onload && frm.doc.__onload.sitio_actual;
		if (actual && actual !== frm.doc.sitio_autorizado && frappe.user.has_role("System Manager")) {
			frm.add_custom_button("Autorizar este sitio", () => {
				frappe.confirm(
					`Desde este sitio se enviarán documentos al ambiente ${frm.doc.ambiente} del MH con las ` +
						`credenciales de ${frappe.utils.escape_html(frm.doc.empresa)}. Si el sitio original sigue ` +
						"funcionando, los dos enviarían documentos. ¿Autorizar este sitio?",
					() => frappe.xcall(`${CONEXION}.autorizar_sitio`, { empresa: frm.doc.name }).then(() => frm.reload_doc())
				);
			});
		}
	},
	validate(frm) {
		// Los dos cambios con más consecuencias se confirman. El servidor exige la misma confirmación
		// (DTE-EMISOR-01 y 02), también por la API.
		const antes = frm.is_new() ? { ambiente: "Pruebas", activo: 1 } : frm.__antes;
		let mensaje = null;
		if (frm.doc.ambiente === "Producción" && antes.ambiente !== "Producción") {
			mensaje = "Pasar a Producción hace que los DTE tengan validez tributaria. ¿Confirmas el cambio?";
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
