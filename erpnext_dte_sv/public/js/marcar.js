// Lo que el servidor dice que se ve. No enumerable: Frappe borra del documento lo que el servidor no conoce cada vez que lo
// recalcula, por ejemplo al elegir un artículo, y la sección se escondería.
function dte_marcar(frm, marca, valor) {
	Object.defineProperty(frm.doc, marca, { value: valor, writable: true, configurable: true, enumerable: false });
}
