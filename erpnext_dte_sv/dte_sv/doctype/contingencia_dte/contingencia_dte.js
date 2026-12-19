// Contingencia DTE: solo lectura. Cada botón aparece solo cuando aplica (RNF-098).
frappe.ui.form.on("Contingencia DTE", {
	refresh(frm) {
		frm.disable_save();
		const d = frm.doc;
		const M = "erpnext_dte_sv.contingencia";
		const e = frappe.utils.escape_html;
		const admin = frappe.user.has_role(["System Manager", "Administrador DTE"]);
		const COLOR = { "Activa": "orange", "Esperando informe técnico": "red", "Enviando al MH": "blue",
			"Evento rechazado": "red", "Detenida por plazo vencido": "red" };
		frm.page.set_indicator(d.estado, COLOR[d.estado] || "green");
		const llamar = (metodo, args) => frappe.xcall(`${M}.${metodo}`, { nombre: d.name, ...args }).then(() => frm.reload_doc());
		frappe.xcall(`${M}.resumen_contingencia`, { nombre: d.name }).then((r) => {
			const lista = (estado) => `/app/dte?contingencia=${encodeURIComponent(d.name)}&estado=${encodeURIComponent(estado)}`;
			const filas = Object.entries(r.por_estado).map(([estado, n]) =>
				`<tr><td><a href="${lista(estado)}">${e(estado)}</a></td><td>${n}</td></tr>`);
			frm.fields_dict.dte_afectados.$wrapper.html(`<table class="table table-bordered"><tr><th>Estado</th><th>DTE</th></tr>` +
				`${filas.join("") || "<tr><td colspan=2>Ninguno</td></tr>"}</table>`);
			// Plazo del evento: «Corregir evento hasta» si fue rechazado, «Lotes hasta» si fue sellado; en rojo a menos de 6 h.
			const plazo = (x) => {
				const valor = x.estado === "Rechazado" ? x.corregir_hasta : x.lotes_hasta;
				if (!valor) return "";
				const rojo = moment(valor).diff(moment(), "hours", true) < 6;
				const nombre = x.estado === "Rechazado" ? "Corregir evento hasta" : "Lotes hasta";
				return `<span class="${rojo ? "text-danger" : ""}">${nombre}: ${e(frappe.datetime.str_to_user(valor))}</span>`;
			};
			const ev = r.eventos.map((x) => `<tr><td><a href="/app/dte/${encodeURIComponent(x.name)}">${e(x.name)}</a></td>` +
				`<td>${e(x.punto_de_venta || "")}</td><td>${e(x.estado)}</td><td>${e(x.situacion || "")}</td>` +
				`<td>${plazo(x)}</td></tr>`);
			frm.fields_dict.eventos.$wrapper.html(`<table class="table table-bordered"><tr><th>Evento</th><th>Punto de venta</th>` +
				`<th>Estado</th><th>Situación</th><th>Plazo</th></tr>${ev.join("") || "<tr><td colspan=5>Ninguno</td></tr>"}</table>`);
			if (admin) {
				r.eventos.filter((x) => x.estado === "Rechazado").forEach((x) =>
					frm.add_custom_button(`Enviar de nuevo el evento ${x.punto_de_venta || x.name}`, () =>
						frappe.confirm("Se vuelve a armar el evento con los datos corregidos y el mismo código de generación. ¿Enviarlo?",
							() => frappe.xcall(`${M}.enviar_evento_de_nuevo`, { evento: x.name }).then(() => frm.reload_doc()))));
			}
			if (r.sin_revision) frm.dashboard.set_headline_alert(e(r.sin_revision), "orange");
		});
		if (!admin) return;
		if (d.como === "Manual" && d.estado === "Activa") {
			frm.add_custom_button("Terminar contingencia", () =>
				frappe.confirm("¿Terminar la contingencia?", () => frappe.xcall(`${M}.terminar_contingencia`, { nombre: d.name })
					.then(() => frm.reload_doc())));
			frm.add_custom_button("Cambiar «Hasta»", () =>
				frappe.prompt({ fieldname: "hasta", fieldtype: "Datetime", label: "Hasta", default: d.hasta,
					description: "Después de esta hora termina sola, en cuanto el MH responde. Vacío: sigue hasta que usted la termine." },
				(v) => llamar("cambiar_hasta", { hasta: v.hasta }), "Cambiar «Hasta»", "Guardar"));
		}
		if (d.estado === "Esperando informe técnico") {
			frm.add_custom_button("Confirmar informe presentado", () =>
				frappe.prompt([
					{ fieldname: "fecha", fieldtype: "Date", label: "Fecha de presentación", reqd: 1 },
					{ fieldname: "comprobante", fieldtype: "Attach", label: "Comprobante de presentación", reqd: 1 },
				], (v) => llamar("confirmar_informe", v), "Confirmar informe presentado", "Confirmar"));
		}
		if (d.estado === "Detenida por plazo vencido") {
			frm.add_custom_button("Registrar prórroga", () =>
				frappe.prompt([
					{ fieldname: "fecha", fieldtype: "Date", label: "Fecha de la autorización del MH", reqd: 1 },
					{ fieldname: "referencia", fieldtype: "Data", label: "Referencia de la autorización", reqd: 1 },
					{ fieldname: "nuevo_plazo", fieldtype: "Datetime", label: "Nuevo plazo", reqd: 1 },
					{ fieldname: "comprobante", fieldtype: "Attach", label: "Comprobante", reqd: 1 },
				], (v) => llamar("registrar_prorroga", v), "Registrar prórroga", "Registrar"));
		}
		if (d.lotes_detenidos) {
			frm.add_custom_button("Enviar lotes pendientes", () => llamar("enviar_lotes_pendientes", {}));
		}
	},
});
