// Correlativo DTE: «Detener numeración» o «Reanudar numeración», según cómo esté la serie (lo decide el servidor).
const DTE_NUMERACION = "erpnext_dte_sv.numeracion_botones";

frappe.ui.form.on("Correlativo DTE", {
	refresh(frm) {
		if (frm.doc.detenida) frm.page.set_indicator(__("Detenida"), "red");
		if (frm.doc.__onload?.se_reanuda) {
			frm.add_custom_button(__("Reanudar numeración"), () => dte_reanudar_numeracion(frm)).addClass("btn-primary");
		}
		if (frm.doc.__onload?.se_detiene) frm.add_custom_button(__("Detener numeración"), () => dte_detener_numeracion(frm));
	},
});

function dte_detener_numeracion(frm) {
	const { empresa, establecimiento, ambiente, ejercicio } = frm.doc;
	frappe.confirm(__("No saldrá ningún DTE de {0} hasta reanudar la numeración. ¿Detenerla?", [frm.doc.name]), async () => {
		await frappe.xcall(`${DTE_NUMERACION}.detener`, { empresa, establecimiento, ambiente, ejercicio }, "POST", { freeze: true });
		frm.reload_doc();
	});
}

// escrito: la respuesta y las horas que la persona ya puso, al volver de «Subir DTE».
async function dte_reanudar_numeracion(frm, escrito = {}) {
	const nombre = frm.doc.name;
	const r = await frappe.xcall(`${DTE_NUMERACION}.comparar`, { nombre }, "POST", { freeze: true });
	const e = (t) => frappe.utils.escape_html(String(t ?? ""));
	const en_erpnext = (f) => f.documento
		? `<a href="${frappe.utils.get_form_link(f.documento_tipo, f.documento)}">${e(f.documento)}</a>` : __("No está");
	const filas = r.faltan.map((f) => `<tr><td>${e(f.numero_control || f.numero)}</td>
		<td>${f.fecha ? frappe.datetime.str_to_user(f.fecha) : ""}</td><td>${e(f.receptor)}</td>
		<td class="text-right">${f.total === undefined ? "" : format_currency(f.total, "USD")}</td>
		<td>${f.sellado ? __("Sí") : __("No")}</td><td>${en_erpnext(f)}</td></tr>`);
	const titulos = [__("Número de control"), __("Fecha"), __("Receptor"), __("Total"), __("Sello del MH"), __("En ERPNext")];
	const siguiente = () => {
		const { ultimo, margen } = cuadro.get_values(true);
		cuadro.fields_dict.siguiente.$wrapper.html(`<p>${__("El siguiente DTE lleva el número {0}", [`<b>${cint(ultimo) + cint(margen) + 1}</b>`])}</p>`);
	};
	const con_respaldo = "eval:doc.restaurado === '1'";
	const cuadro = new frappe.ui.Dialog({
		title: __("Reanudar numeración"),
		size: filas.length ? "extra-large" : "",
		fields: [
			{ fieldtype: "Select", fieldname: "restaurado", reqd: 1, default: escrito.restaurado, label: __("¿Se restauró un respaldo?"),
				options: ["", { value: "1", label: __("Sí") }, { value: "0", label: __("No") }] },
			{ fieldtype: "Section Break", depends_on: con_respaldo },
			{ fieldtype: "Datetime", fieldname: "hora_respaldo", default: escrito.hora_respaldo, label: __("Hora del respaldo"),
				mandatory_depends_on: con_respaldo },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Datetime", fieldname: "hora_dano", default: escrito.hora_dano, label: __("Hora del daño"), mandatory_depends_on: con_respaldo },
			{ fieldtype: "Section Break" },
			{ fieldtype: "HTML", fieldname: "faltan", hidden: !filas.length },
			{ fieldtype: "HTML", fieldname: "numeros" },
			{ fieldtype: "Section Break" },
			{ fieldtype: "Int", fieldname: "ultimo", reqd: 1, default: r.minimo, label: __("Último número usado"), onchange: siguiente,
				description: __("¿Hay una factura con un número mayor que {0}?", [r.minimo]) },
			{ fieldtype: "Column Break" },
			{ fieldtype: "Int", fieldname: "margen", default: r.margen, label: __("Margen de seguridad"), onchange: siguiente },
			{ fieldtype: "Section Break" },
			{ fieldtype: "HTML", fieldname: "siguiente" },
			{ fieldtype: "Data", fieldname: "constancia", hidden: r.constancia === null, default: r.constancia, label: __("Última constancia de renta usada"),
				placeholder: `RENTA-${frm.doc.ejercicio}-00012` },
		],
		primary_action_label: __("Reanudar"),
		async primary_action({ ultimo, margen, restaurado, hora_respaldo, hora_dano, constancia }) {
			await frappe.xcall(`${DTE_NUMERACION}.reanudar`, {
				nombre, ultimo, margen: margen || 0, sin_nube: r.sin_nube ? 1 : 0, perdido: { restaurado, hora_respaldo, hora_dano, constancia },
			}, "POST", { freeze: true });
			cuadro.hide();
			frm.reload_doc();
		},
		secondary_action_label: __("Subir DTE"),
		secondary_action() {
			const { restaurado, hora_respaldo, hora_dano } = cuadro.get_values(true);
			cuadro.hide();
			erpnext_dte_sv.subir_dte(() => dte_reanudar_numeracion(frm, { restaurado, hora_respaldo, hora_dano }));
		},
	});
	cuadro.fields_dict.faltan.$wrapper.html(`<h5>${__("DTE por recuperar de la nube")}</h5>
		<div class="table-responsive" style="max-height: 50vh"><table class="table table-bordered">
		<tr>${titulos.map((t) => `<th>${t}</th>`).join("")}</tr>${filas.join("")}</table></div>`);
	cuadro.fields_dict.numeros.$wrapper.html(`<table class="table table-bordered">
		<tr><th>${__("Último número en ERPNext")}</th><td>${r.en_erpnext}</td></tr>
		<tr><th>${__("Último número en la nube")}</th><td>${r.sin_nube ? e(r.sin_nube) : r.en_la_nube || __("Ninguno")}</td></tr></table>`);
	siguiente();
	cuadro.show();
}
