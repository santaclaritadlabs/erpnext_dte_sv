// La carga de lo que se perdió (ESP-026): en su Data Import, qué documentos trae, «Revisar» y «Validar carga»; en cada borrador suyo, nada que
// lo valide fuera de ella. Qué se puede hacer lo decide el servidor (erpnext_dte_sv.carga).
(() => {
	const METODO = "erpnext_dte_sv.carga.";
	const CADA = 3000; // mientras trabaja en segundo plano
	const e = frappe.utils.escape_html;
	const dinero = (monto) => format_currency(monto, frappe.boot.sysdefaults.currency);

	const fila = (d) => `<tr>
		<td><a href="${frappe.utils.get_form_link(d.doctype, d.nombre)}">${e(d.nombre)}</a></td>
		<td class="text-nowrap">${frappe.datetime.str_to_user(d.fecha)}</td><td>${e(d.persona || "")}</td><td class="text-right text-nowrap">${dinero(d.total)}</td>
		<td style="overflow-wrap: anywhere"><span class="indicator ${d.color}"></span>${e(d.resultado)}</td></tr>`;

	const tabla = (documentos) => `<div class="table-responsive"><table class="table table-sm">
		<thead><tr>${["Documento", "Fecha", "Cliente o proveedor", "Total", "Resultado"].map((t) => `<th>${t}</th>`).join("")}</tr></thead>
		<tbody>${documentos.map(fila).join("")}</tbody></table></div>`;

	const sin_r = (r) => (r ? `<p><span class="indicator orange"></span>${e(r.texto)} <a href="#" data-lista="sin_r">Ver</a></p>` : "");

	const mes = (m, n) => `<p>${e(m.mes)}: ${m.de_la_carga} de la carga y ${m.registradas} ya registradas, ${dinero(m.total)}, crédito fiscal ${dinero(m.credito)}${m.cerrado
		? `. <span class="indicator orange"></span>Mes cerrado: <a href="#" data-lista="${n}">revisa que estas compras ya estaban registradas</a>`
		: ""}</p>`;

	async function pedir(frm, metodo) {
		await frappe.xcall(METODO + metodo, { carga: frm.doc.name });
		await dibujar(frm);
	}

	async function dibujar(frm) {
		const nombre = frm.doc.name;
		const r = await frappe.xcall(`${METODO}estado`, { carga: nombre });
		if (frm.doc.name !== nombre) return;
		frm.page.main.find(".dte-carga").remove();
		frm.clear_custom_buttons();
		if (!r.documentos.length && !r.sin_r) return;
		const { cuantos, total, iva, dte } = r.por_validar;
		const resumen = `${cuantos === 1 ? "1 borrador" : `${cuantos} borradores`} por ${dinero(total)}${iva ? `, con ${dinero(iva)} de impuestos` : ""}`;
		const suman = dte.cuantos ? `. ${dte.cuantos === 1 ? "Su DTE suma" : `Sus ${dte.cuantos} DTE suman`} ${dinero(dte.total)}` : "";
		const borradores = cuantos ? `<p>${resumen}${suman}</p>` : "";
		// El asistente de Data Import oculta el formulario: la carga va encima de él.
		$(`<div class="dte-carga frappe-card p-4 mb-4">${sin_r(r.sin_r)}${borradores}${r.meses.map(mes).join("")}${r.en_curso ? `<p class="text-muted">Trabajando…</p>` : ""}${r.documentos.length ? tabla(r.documentos) : ""}</div>`)
			.prependTo(frm.page.main)
			.on("click", "a[data-lista]", (evento) => {
				evento.preventDefault();
				const m = r.meses[evento.target.dataset.lista];
				frappe.set_route("List", "Purchase Invoice", m
					? { dte_carga: nombre, posting_date: ["between", [m.desde, m.hasta]] }
					: { name: ["in", r.sin_r.compras] });
			});
		clearTimeout(frm.dte_espera);
		if (r.en_curso) frm.dte_espera = setTimeout(() => frm.doc.name === nombre && dibujar(frm), CADA);
		if (r.revisar) frm.add_custom_button("Revisar", () => pedir(frm, "revisar"));
		if (r.validar) {
			frm.add_custom_button("Validar carga", () =>
				frappe.confirm(`¿Dejar en firme ${resumen}?`, () => pedir(frm, "validar_carga"))).addClass("btn-primary");
		}
	}

	const sin_validar = (frm) => {
		if (!frm.doc.dte_carga || frm.doc.docstatus !== 0 || frm.is_dirty()) return;
		frm.page.clear_primary_action();
		frm.dashboard.clear_headline(); // «Valide este documento para confirmar»
	};
	["Sales Invoice", "Purchase Invoice", "Payment Entry"].forEach((dt) => frappe.ui.form.on(dt, { refresh: sin_validar }));

	frappe.ui.form.on("Data Import", {
		refresh(frm) {
			frm.page.main.find(".dte-carga").remove();
			if (frm.doc.dte_carga && !frm.is_new()) dibujar(frm);
		},
	});
})();
