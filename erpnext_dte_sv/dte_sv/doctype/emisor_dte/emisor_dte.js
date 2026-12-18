frappe.ui.form.on("Emisor DTE", {
	onload(frm) {
		// Un emisor nuevo viene con la factura desde el documento que usa el sitio para las ventas de caja.
		if (frm.is_new() && !(frm.doc.tipos_dte || []).length) {
			frappe.xcall("erpnext_dte_sv.dte_sv.doctype.emisor_dte.emisor_dte.filas_propuestas").then((filas) => {
				filas.forEach((f) => frm.add_child("tipos_dte", f));
				frm.refresh_field("tipos_dte");
			});
		}
	},
	refresh(frm) {
		frm.__antes = { ambiente: frm.doc.ambiente, activo: frm.doc.activo };
		frm.set_df_property(
			"certificado_archivo",
			"label",
			frm.doc.certificado_cargado ? "Reemplazar certificado" : "Certificado de firma"
		);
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
