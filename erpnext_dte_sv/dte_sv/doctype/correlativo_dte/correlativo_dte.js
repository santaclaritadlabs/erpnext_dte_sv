// Correlativo DTE: «Reanudar numeración» aparece solo si la serie está detenida (lo decide el servidor).
frappe.ui.form.on("Correlativo DTE", {
	refresh(frm) {
		if (frm.doc.detenida) frm.page.set_indicator(__("Detenida"), "red");
		if (frm.doc.__onload?.se_reanuda) {
			frm.add_custom_button(__("Reanudar numeración"), () => dte_reanudar_numeracion(frm)).addClass("btn-primary");
		}
	},
});

async function dte_reanudar_numeracion(frm) {
	const METODO = "erpnext_dte_sv.numeracion_botones";
	const nombre = frm.doc.name;
	const r = await frappe.xcall(`${METODO}.comparar`, { nombre }, "POST", { freeze: true });
	const e = (t) => frappe.utils.escape_html(String(t ?? ""));
	const en_erpnext = (f) => f.documento
		? `<a href="${frappe.utils.get_form_link(f.documento_tipo, f.documento)}">${e(f.documento)}</a>` : __("No está");
	const filas = r.faltan.map((f) => `<tr><td>${e(f.numero_control || f.numero)}</td>
		<td>${f.fecha ? frappe.datetime.str_to_user(f.fecha) : ""}</td><td>${e(f.receptor)}</td>
		<td class="text-right">${f.total === undefined ? "" : format_currency(f.total, "USD")}</td>
		<td>${f.sellado ? __("Sí") : __("No")}</td><td>${en_erpnext(f)}</td></tr>`);
	const titulos = [__("Número de control"), __("Fecha"), __("Receptor"), __("Total"), __("Sello del MH"), __("En ERPNext")];
	const cuadro = new frappe.ui.Dialog({
		title: __("Reanudar numeración"),
		size: "extra-large",
		fields: [
			{ fieldtype: "HTML", fieldname: "faltan", hidden: !filas.length },
			{ fieldtype: "Int", fieldname: "ultimo", reqd: 1, default: r.ultimo, read_only: !r.a_mano,
				label: r.a_mano ? __("Último número que recibió el MH") : __("Último número usado") },
		],
		primary_action_label: __("Reanudar"),
		async primary_action({ ultimo }) {
			const saltados = ultimo - r.ultimo;
			if (saltados > 0 && !(await dte_confirmar_salto(r.ultimo + 1, ultimo, saltados))) return;
			await frappe.xcall(`${METODO}.reanudar`, { nombre, ultimo }, "POST", { freeze: true });
			cuadro.hide();
			frappe.show_alert({ message: __("El siguiente DTE lleva el número {0}", [ultimo + 1]), indicator: "green" });
			frm.reload_doc();
		},
	});
	cuadro.fields_dict.faltan.$wrapper.html(`<h5>${__("DTE emitidos después del respaldo")}</h5>
		<div class="table-responsive" style="max-height: 50vh"><table class="table table-bordered">
		<tr>${titulos.map((t) => `<th>${t}</th>`).join("")}</tr>${filas.join("")}</table></div>`);
	cuadro.show();
}

function dte_confirmar_salto(desde, hasta, saltados) {
	const texto = __("Se saltan {0} números, del {1} al {2}. El siguiente DTE lleva el {3}.", [saltados, desde, hasta, hasta + 1]);
	return new Promise((listo) => frappe.confirm(texto, () => listo(true), () => listo(false)));
}
