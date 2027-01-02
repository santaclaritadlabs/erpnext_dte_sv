"""Saca de un sitio su configuración, sin clientes, facturas ni contraseñas, para crear con ella otro sitio (ESP-025).

Solo lee la base de datos. Lo que pasa está en reglas/copia_configuracion.py."""

import gzip
import re
import subprocess
import tarfile
from collections import Counter
from pathlib import Path

import frappe
from frappe.database import get_command
from frappe.model import child_table_fields

from erpnext_dte_sv import ambiente_del_sitio
from erpnext_dte_sv.reglas import copia_configuracion as reglas
from erpnext_dte_sv.reglas.configuracion import codigo_ambiente

MODULO = "DTE SV"
SISTEMA = {"name", "creation", "modified", "owner", "modified_by", "docstatus", "idx"}
DE_USUARIOS = ("_user_tags", "_comments", "_assign", "_liked_by", "_seen")
TEXTO = {"Small Text", "Text", "Long Text", "Text Editor", "HTML Editor", "Code", "Markdown Editor"}
# Estos DocTypes pueden llevar un archivo: el logo, el membrete o una imagen de un formato.
CON_ARCHIVOS = ("Letter Head", "Company", "Print Format")
ARCHIVO = re.compile(r"/(?:private/)?files/[^\"'\\ )<>?&]+")


def copiar(*, con_productos=False):
	"""Escribe los archivos en la carpeta privada de respaldos. Devuelve sus rutas, los textos que pasaron y lo que no pasó."""
	if frappe.conf.db_type != "mariadb":
		frappe.throw(reglas.SOLO_MARIADB)
	copia = Copia(con_productos=con_productos)
	copia.leer()
	nombre = (
		f"{frappe.utils.now_datetime():%Y%m%d_%H%M%S}-{frappe.scrub(frappe.local.site).replace('.', '_')}"
	)
	carpeta = Path(frappe.get_site_path("private", "backups"))
	base, logos = carpeta / f"{nombre}-configuracion.sql.gz", carpeta / f"{nombre}-logos.tar"
	with gzip.open(base, "wt", encoding="utf-8") as salida:
		salida.write(
			f"-- Solo configuracion, Frappe {frappe.__version__}\n{_estructura()}\nSET FOREIGN_KEY_CHECKS=0;\n"
		)
		salida.writelines(copia.partes)
	with tarfile.open(logos, "w") as salida:
		for url in copia.archivos:
			# bench restore quita las dos primeras carpetas de cada ruta.
			privado = url.startswith("/private/")
			ruta = Path(frappe.get_site_path(*([] if privado else ["public"]), *url.strip("/").split("/")))
			if ruta.is_file():
				salida.add(ruta, f"./sitio{'' if privado else '/public'}{url}")
	return [base, logos], copia.textos, copia.fuera


def _estructura():
	"""La definición de todas las tablas, sin filas."""
	conf = frappe.conf
	programa, opciones, _nombre = get_command(
		socket=conf.db_socket,
		host=conf.db_host,
		port=conf.db_port,
		user=conf.db_user or conf.db_name,
		password=conf.db_password,
		db_name=conf.db_name,
		extra=["--no-data", "--skip-comments"],
		dump=True,
	)
	return subprocess.run([programa, *opciones], check=True, capture_output=True, text=True).stdout


class Copia:
	def __init__(self, *, con_productos):
		self.doctypes = {
			d.name: d
			for d in frappe.get_all("DocType", fields=["name", "istable", "issingle", "is_virtual", "module"])
		}
		catalogos = {d for d, x in self.doctypes.items() if x.module == MODULO and d.endswith(" MH")}
		self.lista = reglas.permitidos(catalogos, con_productos=con_productos) & set(self.doctypes)
		self.pasan = self.lista | {"Address", "User", "File"} | (set(reglas.UNICOS) & set(self.doctypes))
		self.partes, self.archivos, self.textos, self.fuera = [], [], [], Counter()
		self.de_fabrica = set()
		self.sitio = reglas.sitio_de_la_copia(ambiente_del_sitio.del_sitio())

	def leer(self):
		for doctype in sorted(self.lista):
			self.tabla(doctype)
		self.tabla("User", "name in %(nombres)s", nombres=list(reglas.USUARIOS))
		direcciones = (
			"name in (select parent from `tabDynamic Link` where parenttype='Address' and link_doctype='Company')"
			" or name in (select direccion from `tabEstablecimiento DTE`)"
		)
		self.tabla("Address", direcciones)
		for hija, campos in sorted(self.hijas().items()):
			filtro = (
				"(parenttype, parentfield) in %(campos)s and (parenttype != 'User' or parent in %(usuarios)s)"
			)
			if hija == "Dynamic Link":
				filtro += " and (parenttype != 'Address' or link_doctype = 'Company')"
			self.tabla(hija, filtro, campos=campos, usuarios=list(reglas.USUARIOS))
		self.unicos()
		self.omisiones()
		self.tabla("File", "is_folder = 1 and name in ('Home', 'Home/Attachments')")
		if self.archivos:
			self.tabla("File", "file_url in %(archivos)s", archivos=self.archivos)
		self.contar_lo_que_no_pasa()

	def hijas(self):
		"""{tabla hija: [(DocType, campo)]} de los DocTypes que pasan."""
		salida = {}
		for doctype in self.pasan:
			campos = reglas.CAMPOS.get(doctype) or reglas.UNICOS.get(doctype)
			for f in frappe.get_meta(doctype).get_table_fields():
				if (campos is None or f.fieldname in campos) and not self.agregado(f):
					salida.setdefault(f.options, []).append((doctype, f.fieldname))
		return salida

	def tabla(self, doctype, filtro="1=1", **valores):
		if self.doctypes[doctype].is_virtual:
			return
		filas = frappe.db.sql(f"select * from `tab{doctype}` where {filtro}", valores, as_dict=True)
		salen = [r for r in filas if self.limpiar(doctype, r)]
		if len(salen) < len(filas):
			self.fuera[f"{doctype} (de un cliente, proveedor o usuario, o programa del sitio)"] = len(
				filas
			) - len(salen)
		self.escribir(f"tab{doctype}", salen)

	def limpiar(self, doctype, fila):
		"""Quita de la fila lo que no pasa. Devuelve False si la fila entera no pasa."""
		meta = frappe.get_meta(doctype)
		if reglas.no_pasa(doctype, fila):
			return False
		self.quitar_agregados(doctype, meta, fila)
		# La definición de un DocType no enlaza datos.
		for f in [] if doctype in ("DocType", "DocField") else meta.fields:
			valor = fila.get(f.fieldname)
			if not valor or not self.ajeno(f, fila):
				continue
			if meta.istable and (f.reqd or f.options == "User" or f.fieldtype == "Dynamic Link"):
				return False
			fila[f.fieldname] = None
			if f.fieldtype != "Password" and f.options != "User":
				self.fuera[f"{doctype}: campo {f.label or f.fieldname}"] += 1
		self.recortar(doctype, meta, fila)
		self.anotar_textos(doctype, meta, fila)
		return True

	def agregado(self, campo):
		"""Si el campo lo agregó la empresa u otra aplicación y su valor no pasa."""
		return campo.get("is_custom_field") and not reglas.agregado_que_pasa(campo.fieldname, campo.fieldtype)

	def quitar_agregados(self, doctype, meta, fila):
		"""También vacía las columnas que Frappe deja en la tabla cuando se borra un campo."""
		for c, valor in fila.items():
			if not valor or c in SISTEMA or c in DE_USUARIOS or c in child_table_fields:
				continue
			campo = meta.get_field(c)
			if self.agregado(campo) if campo else doctype not in ("DocType", "DocField"):
				fila[c] = None
				self.fuera[f"{doctype}: campo {(campo and campo.label) or c}"] += 1

	def ajeno(self, campo, fila):
		"""Si el campo es una contraseña o enlaza un documento que no pasa."""
		if campo.fieldtype == "Password":
			return True
		if campo.fieldtype == "Link" and campo.options == "User":
			return fila[campo.fieldname] not in reglas.USUARIOS
		destino = {"Link": campo.options, "Dynamic Link": fila.get(campo.options)}.get(campo.fieldtype)
		return destino in self.doctypes and destino not in self.pasan

	def recortar(self, doctype, meta, fila):
		fila.update({c: None for c in DE_USUARIOS if c in fila})
		fila.update(
			{c: "Administrator" for c in ("owner", "modified_by") if fila.get(c) not in (None, "Guest")}
		)
		if campos := reglas.CAMPOS.get(doctype):
			omision = {f.fieldname: f.default for f in meta.fields}
			fila.update({c: omision.get(c) for c in fila if c not in campos and c not in SISTEMA})
		fila.update(reglas.VALORES.get(doctype, {}))
		if doctype == "User":
			fila.update(first_name=fila.name, full_name=fila.name, username=fila.name.lower())
			fila.email = reglas.USUARIOS[fila.name]
		elif doctype == reglas.EMISOR:
			fila.ambiente = self.sitio.ambiente
			fila.codigo_ambiente = codigo_ambiente(fila.ambiente)
			fila.activo = fila.activo and bool(fila.ambiente)

	def escribir(self, tabla, filas):
		if not filas:
			return
		columnas = frappe.db.sql(f"show columns from `{tabla}`", as_dict=True)
		obligatorias = {c.Field for c in columnas if c.Null == "NO"}
		nombres = [c.Field for c in columnas]

		def valor(fila, c):
			return "DEFAULT" if fila[c] is None and c in obligatorias else frappe.db.mogrify("%s", (fila[c],))

		for i in range(0, len(filas), 200):
			valores = ",\n".join(f"({','.join(valor(r, c) for c in nombres)})" for r in filas[i : i + 200])
			self.partes.append(
				f"INSERT INTO `{tabla}` ({','.join(f'`{c}`' for c in nombres)}) VALUES\n{valores};\n"
			)

	def unicos(self):
		filas = frappe.db.sql("select * from tabSingles", as_dict=True)
		pasan = []
		for r in filas:
			campo = self.doctypes.get(r.doctype) and frappe.get_meta(r.doctype).get_field(r.field)
			if r.doctype in reglas.UNICOS and r.field in SISTEMA:
				# Sin estas filas Frappe toma el documento por uno nuevo y no deja guardarlo.
				pasan.append({**r, "value": "Administrator"} if r.field in ("owner", "modified_by") else r)
			elif r.field in reglas.UNICOS.get(r.doctype, ()) and not (
				campo and self.ajeno(campo, {r.field: r.value})
			):
				pasan.append(r)
				self.anotar(f"{r.doctype}: {r.field}", r.value, largo=campo and campo.fieldtype in TEXTO)
			elif r.value not in (None, "", "0") and campo and r.doctype != ambiente_del_sitio.SITIO:
				self.fuera[f"{r.doctype} (ajustes)"] += 1
		suyo = [
			{"doctype": ambiente_del_sitio.SITIO, "field": c, "value": v}
			for c, v in self.sitio._asdict().items()
		]
		self.escribir("tabSingles", pasan + suyo)
		self.buscar_archivos("".join(r["value"] or "" for r in pasan if r["doctype"] == "Navbar Settings"))

	def omisiones(self):
		filas = frappe.db.sql(
			"select * from tabDefaultValue where parent in ('__default', '__global')", as_dict=True
		)
		self.escribir("tabDefaultValue", [r for r in filas if r.defkey in reglas.OMISIONES])

	def anotar_textos(self, doctype, meta, fila):
		if doctype in CON_ARCHIVOS:
			self.buscar_archivos("\n".join(v for v in fila.values() if isinstance(v, str)))
		padre = (fila.parenttype, fila.parent) if meta.istable else (doctype, fila.name)
		if not meta.istable and reglas.de_fabrica(fila):
			self.de_fabrica.add(padre)
		if doctype in ("User", "File") or padre in self.de_fabrica:
			return
		mostrar = padre[0] not in reglas.SOLO_DUDOSOS
		lugar = f"{fila.parenttype} {fila.parent}, {doctype}" if meta.istable else f"{doctype} {fila.name}"
		for c, v in fila.items():
			campo = meta.get_field(c)
			self.anotar(f"{lugar}: {c}", v, largo=mostrar and campo and campo.fieldtype in TEXTO)

	def anotar(self, lugar, texto, *, largo):
		"""Un texto largo se anota siempre; uno corto, solo si parece contener un dato personal."""
		if texto and isinstance(texto, str) and (largo or reglas.parece(texto)):
			self.textos.append(reglas.linea(lugar, texto))

	def buscar_archivos(self, texto):
		encontrados = {u for u in ARCHIVO.findall(texto) if ".." not in u}
		self.archivos = sorted({*self.archivos, *encontrados})

	def contar_lo_que_no_pasa(self):
		for d in self.doctypes.values():
			if d.name not in self.pasan and not (d.istable or d.issingle or d.is_virtual):
				if cantidad := frappe.db.count(d.name):
					self.fuera[d.name] = cantidad
