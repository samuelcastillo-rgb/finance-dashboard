"""Pestaña "Mi portafolio": compras guardadas, ventas, valoración, gráficas y simulador.

Los cálculos viven en finanzas/portafolio.py; las compras y las ventas se guardan en la base
(tablas posiciones y ventas).
"""
import hmac
from datetime import date

import pandas as pd
import streamlit as st

from dashboard.carga import descargar_precios_cierre, exposiciones_sectoriales, precios_recientes
from dashboard.formato import _color_variacion, _mapear, _pct, _usd
from dashboard.graficos import (
    grafico_ganancia_por_sector,
    grafico_ganancia_por_ticker,
    grafico_pesos,
    grafico_pesos_sector,
)
from dashboard.montecarlo import simulacion_montecarlo
from dashboard.tarjetas import mostrar_kpis, titulo_seccion
from finanzas import almacenamiento
from finanzas import portafolio as pf
from finanzas.montecarlo import preparar_entrada


def clave_portafolio():
    """Clave opcional de la pestaña ([portafolio] clave = "..." en los secrets)."""
    try:
        return st.secrets.get('portafolio', {}).get('clave')
    except Exception:
        return None


def editor_posiciones():
    """Tabla editable de compras. Devuelve las compras tal como están en el editor (limpias)."""
    if 'posiciones' not in st.session_state:
        try:
            guardadas = almacenamiento.cargar_posiciones()
        except Exception as e:
            st.error(f"No se pudieron leer las compras guardadas: {e}")
            guardadas = None
        st.session_state.posiciones_en_base = guardadas is not None
        st.session_state.posiciones = pf.limpiar_posiciones(guardadas)
        st.session_state.version_editor = 0

    with st.container(border=True):
        titulo_seccion("Mis compras",
                       "Una fila por compra (puedes repetir un ticker si compraste en varias fechas). "
                       "Agrega filas con «+», bórralas seleccionándolas y usando la papelera.")
        para_editor = st.session_state.posiciones.copy()
        para_editor['Fecha'] = pd.to_datetime(para_editor['Fecha'], errors='coerce')
        editado = st.data_editor(
            para_editor, num_rows='dynamic', hide_index=True, width='stretch',
            key=f"editor_posiciones_{st.session_state.version_editor}",
            column_config={
                'Ticker': st.column_config.TextColumn('Ticker', required=True),
                'Fecha': st.column_config.DateColumn('Fecha de compra', format='DD/MM/YYYY',
                                                     min_value=date(1950, 1, 1), max_value=date.today()),
                'Precio_Compra': st.column_config.NumberColumn('Precio de compra (USD)', min_value=0.0,
                                                               format='%.2f', required=True),
                'Cantidad': st.column_config.NumberColumn('Cantidad', min_value=0.0, format='%.4f',
                                                          required=True),
            })
        limpias = pf.limpiar_posiciones(editado)
        hay_cambios = not limpias.equals(pf.limpiar_posiciones(st.session_state.posiciones))

        col_boton, col_aviso = st.columns([1, 3])
        if col_boton.button('💾 Guardar cambios', disabled=not hay_cambios, width='stretch'):
            try:
                if st.session_state.posiciones_en_base:
                    almacenamiento.guardar_posiciones(limpias)
                st.session_state.posiciones = limpias
                st.session_state.version_editor += 1
                incompletas = len(editado.dropna(how='all')) - len(limpias)
                st.session_state.aviso_portafolio = (
                    f"Compras guardadas ({len(limpias)})."
                    + (f" Se descartaron {incompletas} filas incompletas (falta ticker, precio o cantidad)."
                       if incompletas > 0 else ""))
                st.rerun()
            except Exception as e:
                st.error(f"No se pudieron guardar las compras: {e}")
        if hay_cambios:
            col_aviso.caption("Tienes cambios sin guardar. Los cálculos de abajo ya los incluyen.")
        elif st.session_state.get('aviso_portafolio'):
            col_aviso.success(st.session_state.pop('aviso_portafolio'))
    return limpias


def _md(texto):
    """Escapa los «$» para que Markdown no los tome como fórmulas."""
    return texto.replace('$', '\\$')


def _fecha_texto(f):
    return f.strftime('%d/%m/%Y') if f is not None and pd.notna(f) else 'sin fecha'


def cargar_ventas_sesion():
    """Ventas registradas: se leen de la base una vez por sesión."""
    if 'ventas' not in st.session_state:
        try:
            guardadas = almacenamiento.cargar_ventas()
        except Exception as e:
            st.error(f"No se pudieron leer las ventas guardadas: {e}")
            guardadas = None
        st.session_state.ventas = pf.limpiar_ventas(guardadas)
        st.session_state.version_editor_ventas = 0
    return st.session_state.ventas


def seccion_vender(hay_cambios, precios):
    """Formulario «Vender»: descuenta las acciones de las compras y registra la ganancia realizada."""
    with st.container(border=True):
        titulo_seccion("💸 Vender",
                       "Registra una venta: se descuenta de tus compras y se guarda la ganancia o pérdida "
                       "realizada con el precio de compra de cada una.")
        posiciones = st.session_state.posiciones
        if posiciones.empty:
            st.caption("No tienes compras guardadas para vender.")
            return
        if hay_cambios:
            st.info("Guarda los cambios de la tabla de compras antes de registrar una venta.")
            return

        c1, c2, c3, c4 = st.columns(4)
        ticker = c1.selectbox("Ticker", list(dict.fromkeys(posiciones['Ticker'])), key='venta_ticker')
        lotes = pf.lotes_de(posiciones, ticker)
        fifo, elegir = "Las más antiguas primero", "Elegir compras"
        metodo = st.radio("¿De qué compras salen las acciones?", [fifo, elegir], horizontal=True,
                          key='venta_metodo',
                          help="Si vendiste exactamente lo de ciertas compras, elígelas. Se toman en el orden "
                               "en que las selecciones.")
        orden = None
        if metodo == elegir:
            orden = st.multiselect(
                "Compras", list(lotes.index), key=f'venta_lotes_{ticker}',
                format_func=lambda i: (f"{_fecha_texto(lotes.loc[i, 'Fecha'])} · {lotes.loc[i, 'Cantidad']:,.4g} "
                                       f"a {_usd(lotes.loc[i, 'Precio_Compra'])}"))
            disponible = float(lotes.loc[orden, 'Cantidad'].sum()) if orden else 0.0
        else:
            disponible = float(lotes['Cantidad'].sum())
        cantidad = c2.number_input(f"Cantidad (tienes {disponible:,.4g})", min_value=0.0,
                                   value=disponible, step=1.0, format='%.4f',
                                   key=f'venta_cantidad_{ticker}_{metodo}_{disponible}')
        precio = c3.number_input("Precio de venta (USD)", min_value=0.0, value=float(precios.get(ticker) or 0.0),
                                 step=1.0, format='%.2f', key=f'venta_precio_{ticker}',
                                 help="Por defecto, el último precio disponible.")
        fecha = c4.date_input("Fecha de venta", value=date.today(), min_value=date(1950, 1, 1),
                              max_value=date.today(), format='DD/MM/YYYY', key='venta_fecha')

        if metodo == elegir and not orden:
            st.caption("Elige de qué compras salen las acciones.")
            return
        try:
            restantes, nuevas = pf.registrar_venta(posiciones, ticker, cantidad, precio, fecha, orden)
        except ValueError as e:
            st.warning(str(e))
            return
        t = pf.totales_ventas(nuevas)
        detalle = " + ".join(f"{f.Cantidad:,.4g} comprada{'s' if f.Cantidad != 1 else ''} a "
                             f"{_usd(f.Precio_Compra)} ({_fecha_texto(f.Fecha_Compra)})"
                             for f in nuevas.itertuples())
        texto = "Ganancia realizada" if t['ganancia'] >= 0 else "Pérdida realizada"
        st.markdown(_md(f"**{texto}: {_usd(t['ganancia'], signo=True)} ({_pct(t['ganancia_pct'])})** · "
                        f"recibes {_usd(t['ingreso'])} por {cantidad:,.4g} {ticker} · costo {_usd(t['costo'])}  \n"
                        f"Sale de: {detalle}"))
        if st.button("Registrar venta", type='primary', key='venta_registrar'):
            ventas = pd.concat([cargar_ventas_sesion(), nuevas], ignore_index=True)
            try:
                if st.session_state.posiciones_en_base:
                    almacenamiento.guardar_venta(restantes, ventas)
            except Exception as e:
                st.error(f"No se pudo guardar la venta: {e}")
                return
            st.session_state.posiciones = restantes
            st.session_state.version_editor += 1
            st.session_state.ventas = pf.limpiar_ventas(ventas)
            st.session_state.version_editor_ventas += 1
            st.session_state.pop('venta_metodo', None)     # la próxima venta vuelve a empezar en FIFO
            st.session_state.aviso_portafolio = _md(f"Venta registrada: {cantidad:,.4g} {ticker} a {_usd(precio)} · "
                                                    f"{texto.lower()} {_usd(t['ganancia'], signo=True)}.")
            st.rerun()


def seccion_ventas():
    """Ventas realizadas: ganancia o pérdida ya cobrada, tabla y edición a mano."""
    ventas = cargar_ventas_sesion()
    with st.container(border=True):
        titulo_seccion("Ventas realizadas",
                       "Ganancia o pérdida ya realizada: no cambia con el precio de mercado. Cada fila es la "
                       "parte de una compra que vendiste.")
        if ventas.empty:
            st.caption("Todavía no hay ventas. Usa «Vender» o agrégalas a mano abajo (por ejemplo, las que ya "
                       "quitaste de la tabla de compras).")
        else:
            t = pf.totales_ventas(ventas)
            v = pf.valorar_ventas(ventas)
            anio = date.today().year
            del_anio = v[pd.to_datetime(v['Fecha_Venta']).dt.year == anio]
            mostrar_kpis([
                ("Ganancia realizada", _usd(t['ganancia'], signo=True), _pct(t['ganancia_pct']) + " sobre el costo"),
                (f"Realizada en {anio}", _usd(float(del_anio['Ganancia_USD'].sum()), signo=True),
                 f"{len(del_anio)} venta{'s' if len(del_anio) != 1 else ''}"),
                ("Recibido por ventas", _usd(t['ingreso']), f"costo {_usd(t['costo'])}"),
                ("Ventas", str(t['n_ventas']), f"{t['ganadoras']} con ganancia · {t['perdedoras']} con pérdida"),
            ])
            st.write("")
            vista = v.sort_values('Fecha_Venta', ascending=False)[
                ['Ticker', 'Fecha_Compra', 'Fecha_Venta', 'Dias', 'Cantidad', 'Precio_Compra', 'Precio_Venta',
                 'Costo_USD', 'Ingreso_USD', 'Ganancia_USD', 'Ganancia_%']].rename(columns={
                    'Fecha_Compra': 'Fecha compra', 'Fecha_Venta': 'Fecha venta', 'Dias': 'Días',
                    'Precio_Compra': 'Precio compra', 'Precio_Venta': 'Precio venta', 'Costo_USD': 'Costo',
                    'Ingreso_USD': 'Recibido', 'Ganancia_USD': 'Ganancia USD', 'Ganancia_%': 'Ganancia %'})
            estilo = vista.style.format({
                'Fecha compra': lambda f: _fecha_texto(f) if f is not None and pd.notna(f) else '—',
                'Fecha venta': _fecha_texto, 'Días': '{:,.0f}', 'Cantidad': '{:,.4g}',
                'Precio compra': '${:,.2f}', 'Precio venta': '${:,.2f}', 'Costo': '${:,.2f}',
                'Recibido': '${:,.2f}', 'Ganancia USD': '{:+,.2f}', 'Ganancia %': '{:+.2f}%'}, na_rep='—')
            estilo = _mapear(estilo, _color_variacion, ['Ganancia USD', 'Ganancia %'])
            st.dataframe(estilo, hide_index=True, width='stretch')
            por_ticker = v.groupby('Ticker', as_index=False)[['Costo_USD', 'Ganancia_USD']].sum()
            por_ticker['Ganancia_%'] = por_ticker['Ganancia_USD'] / por_ticker['Costo_USD'] * 100
            if len(por_ticker) > 1:
                st.plotly_chart(grafico_ganancia_por_ticker(por_ticker), width='stretch', key='gan_ventas')

        with st.expander("Agregar o corregir ventas a mano"):
            para_editor = ventas.copy()
            for col in ('Fecha_Compra', 'Fecha_Venta'):
                para_editor[col] = pd.to_datetime(para_editor[col], errors='coerce')
            editado = st.data_editor(
                para_editor, num_rows='dynamic', hide_index=True, width='stretch',
                key=f"editor_ventas_{st.session_state.version_editor_ventas}",
                column_config={
                    'Ticker': st.column_config.TextColumn('Ticker', required=True),
                    'Fecha_Compra': st.column_config.DateColumn('Fecha de compra', format='DD/MM/YYYY',
                                                                min_value=date(1950, 1, 1), max_value=date.today()),
                    'Precio_Compra': st.column_config.NumberColumn('Precio de compra (USD)', min_value=0.0,
                                                                   format='%.2f', required=True),
                    'Fecha_Venta': st.column_config.DateColumn('Fecha de venta', format='DD/MM/YYYY', required=True,
                                                               min_value=date(1950, 1, 1), max_value=date.today()),
                    'Precio_Venta': st.column_config.NumberColumn('Precio de venta (USD)', min_value=0.0,
                                                                  format='%.2f', required=True),
                    'Cantidad': st.column_config.NumberColumn('Cantidad', min_value=0.0, format='%.4f',
                                                              required=True),
                })
            limpias = pf.limpiar_ventas(editado)
            hay_cambios = not limpias.equals(ventas)
            st.caption("Editar aquí no cambia tus compras: sirve para registrar ventas que ya quitaste de la tabla "
                       "de compras o para corregir una venta.")
            if st.button('💾 Guardar ventas', disabled=not hay_cambios, key='guardar_ventas'):
                try:
                    if st.session_state.posiciones_en_base:
                        almacenamiento.guardar_ventas(limpias)
                    st.session_state.ventas = limpias
                    st.session_state.version_editor_ventas += 1
                    incompletas = len(editado.dropna(how='all')) - len(limpias)
                    st.session_state.aviso_ventas = (
                        f"Ventas guardadas ({len(limpias)})."
                        + (f" Se descartaron {incompletas} filas incompletas." if incompletas > 0 else ""))
                    st.rerun()
                except Exception as e:
                    st.error(f"No se pudieron guardar las ventas: {e}")
            if st.session_state.get('aviso_ventas'):
                st.success(st.session_state.pop('aviso_ventas'))


def mostrar_distribucion(resumen):
    """Dona con el peso de la cartera por ticker o, con el botón "Por sector", por sector.
    Los ETFs se reparten entre los sectores que tienen dentro."""
    # El subtítulo depende del botón, que se dibuja debajo: se lee su valor de la sesión
    por_sector = st.session_state.get('distribucion_vista') == "Por sector"
    titulo_seccion("Distribución de la cartera",
                   "Peso de cada sector sobre el valor actual · los ETFs se reparten entre los sectores "
                   "que tienen dentro" if por_sector else "Peso de cada ticker sobre el valor actual")
    vista = st.segmented_control("Ver distribución", ["Por ticker", "Por sector"], default="Por ticker",
                                 key='distribucion_vista', label_visibility='collapsed') or "Por ticker"
    if not resumen['Valor_USD'].fillna(0).gt(0).any():
        st.info("Sin precios para calcular la distribución.")
        return
    if vista == "Por ticker":
        st.plotly_chart(grafico_pesos(resumen), width='stretch', key='pie_portafolio')
        return
    con_valor = resumen[resumen['Valor_USD'].fillna(0) > 0]
    sectores = pf.pesos_por_sector(con_valor, exposiciones_sectoriales(tuple(sorted(con_valor['Ticker']))))
    st.plotly_chart(grafico_pesos_sector(sectores), width='stretch', key='pie_sectores')
    sin_dato = sectores.loc[sectores['Sector'] == pf.SIN_SECTOR, 'Tickers']
    if not sin_dato.empty:
        st.caption(f"Sin sector en Yahoo: {sin_dato.iloc[0]}.")


def mostrar_ganancia(resumen):
    """Barras de ganancia / pérdida por ticker o, con el botón "Por sector", aproximada por sector."""
    por_sector = st.session_state.get('ganancia_vista') == "Por sector"
    titulo_seccion("Ganancia / pérdida por sector" if por_sector else "Ganancia / pérdida por ticker",
                   "Aproximada: cada ETF reparte su ganancia entre sus sectores según su composición de hoy"
                   if por_sector else "En USD, sumando todas las compras de cada ticker")
    vista = st.segmented_control("Ver ganancia", ["Por ticker", "Por sector"], default="Por ticker",
                                 key='ganancia_vista', label_visibility='collapsed') or "Por ticker"
    if not resumen['Ganancia_USD'].notna().any():
        st.info("Sin precios para calcular la ganancia.")
        return
    if vista == "Por ticker":
        st.plotly_chart(grafico_ganancia_por_ticker(resumen), width='stretch', key='gan_portafolio')
        return
    con_precio = resumen[resumen['Ganancia_USD'].notna()]
    sectores = pf.ganancia_por_sector(con_precio, exposiciones_sectoriales(tuple(sorted(con_precio['Ticker']))))
    st.plotly_chart(grafico_ganancia_por_sector(sectores), width='stretch', key='gan_sectores')
    with st.expander("Cómo se calcula"):
        st.markdown(
            "- Una **acción** cuenta completa en su sector.\n"
            "- Un **ETF** reparte lo invertido y su valor de hoy entre sus sectores con los pesos que "
            "publica Yahoo; es decir, se supone que todas sus partes rindieron lo mismo que el ETF.\n"
            "- **Ganancia %** = ganancia del sector ÷ lo invertido en ese sector.\n"
            "- **Aporta (pts)** = ganancia del sector ÷ lo invertido en toda la cartera: la suma de "
            "todos los sectores da la ganancia % total de tu cartera.\n\n"
            "Es una aproximación: un ETF cambia su composición con el tiempo, y dentro de un ETF un "
            "sector pudo subir más que otro.")


def mostrar_montecarlo(resumen):
    """Simulación Monte Carlo del valor futuro de la cartera (motor en Rust + WebAssembly)."""
    with st.container(border=True):
        titulo_seccion("Simulación Monte Carlo",
                       "Miles de escenarios posibles para el valor de tu cartera, a partir de cómo se "
                       "movieron sus tickers en los últimos 5 años. Con «Aporte mensual» ves cómo cambiaría "
                       "si agregas dinero cada mes, repartido en partes iguales entre tus tickers. No es "
                       "una predicción: supone que el futuro se parece al pasado.")
        valores = dict(zip(resumen['Ticker'], resumen['Valor_USD'], strict=True))
        precios = descargar_precios_cierre(tuple(valores))
        entrada = preparar_entrada(precios, valores)
        if entrada['excluidos']:
            st.caption("No incluidos: " + " · ".join(f"{t} ({motivo})" for t, motivo in entrada['excluidos'].items()))
        if not entrada['tickers']:
            st.info("Ningún ticker tiene al menos 1 año de precios históricos para simular.")
            return
        simulacion_montecarlo(entrada, key='montecarlo_portafolio')


def mostrar_portafolio():
    clave = clave_portafolio()
    if not clave:
        st.warning("Esta pestaña no tiene clave: cualquiera con el enlace de la app puede ver tus compras. "
                   "Agrega `[portafolio]` y `clave = \"...\"` en los secrets para protegerla.")
    posiciones = editor_posiciones()
    if not st.session_state.posiciones_en_base:
        st.info("No hay base de datos configurada: las compras y ventas se pierden al cerrar la app.")
    hay_cambios = not posiciones.equals(pf.limpiar_posiciones(st.session_state.posiciones))

    tickers = tuple(dict.fromkeys(list(posiciones['Ticker']) + list(st.session_state.posiciones['Ticker'])))
    precios, fecha_precios = precios_recientes(tickers)
    lotes = pf.valorar_lotes(posiciones, precios)
    seccion_vender(hay_cambios, precios)

    # --- Resumen de la cartera ---
    if not lotes.empty:
        t = pf.totales(lotes)
        resumen = pf.resumir_por_ticker(lotes)
        texto_fecha = f"Precios al {fecha_precios:%d/%m/%Y}" if fecha_precios is not None else "Sin precios"
        kpis = [
            ("Valor actual", _usd(t['valor']), texto_fecha),
            ("Invertido", _usd(t['costo']), f"{len(lotes)} compras · {len(resumen)} tickers"),
            ("Ganancia / pérdida", _usd(t['ganancia'], signo=True), _pct(t['ganancia_pct'])),
        ]
        if resumen['Peso_%'].notna().any():
            mayor = resumen.loc[resumen['Peso_%'].idxmax()]
            kpis.append(("Mayor peso", mayor['Ticker'], f"{mayor['Peso_%']:.1f}% de la cartera"))
        mostrar_kpis(kpis)
        if t['sin_precio']:
            st.warning("Sin precio actual (revisa el ticker): " + ", ".join(t['sin_precio'])
                       + ". No se incluyen en los totales.")
        st.write("")

        with st.container(border=True):
            titulo_seccion("Participaciones por ticker",
                           "Suma de todas las compras de cada ticker · peso = valor actual / valor total")
            vista = resumen.rename(columns={
                'Precio_Promedio': 'Precio prom.', 'Precio_Actual': 'Precio actual',
                'Costo_USD': 'Invertido', 'Valor_USD': 'Valor actual',
                'Ganancia_USD': 'Ganancia USD', 'Ganancia_%': 'Ganancia %', 'Peso_%': 'Peso %'})
            estilo = vista.style.format({
                'Cantidad': '{:,.4g}', 'Precio prom.': '${:,.2f}', 'Precio actual': '${:,.2f}',
                'Invertido': '${:,.2f}', 'Valor actual': '${:,.2f}', 'Ganancia USD': '{:+,.2f}',
                'Ganancia %': '{:+.2f}%'}, na_rep='—')
            estilo = _mapear(estilo, _color_variacion, ['Ganancia USD', 'Ganancia %'])
            st.dataframe(estilo, hide_index=True, width='stretch', column_config={
                'Peso %': st.column_config.ProgressColumn('Peso %', min_value=0, max_value=100,
                                                          format='%.1f%%')})

        izq, der = st.columns(2)
        with izq:
            with st.container(border=True):
                mostrar_distribucion(resumen)

        with der:
            with st.container(border=True):
                mostrar_ganancia(resumen)

        with st.expander("Detalle por compra"):
            detalle = lotes[['Ticker', 'Fecha', 'Cantidad', 'Precio_Compra', 'Precio_Actual',
                             'Costo_USD', 'Valor_USD', 'Ganancia_USD', 'Ganancia_%']].rename(columns={
                'Precio_Compra': 'Precio compra', 'Precio_Actual': 'Precio actual', 'Costo_USD': 'Invertido',
                'Valor_USD': 'Valor actual', 'Ganancia_USD': 'Ganancia USD', 'Ganancia_%': 'Ganancia %'})
            estilo = detalle.style.format({
                'Fecha': lambda f: f.strftime('%d/%m/%Y') if pd.notna(f) and f is not None else '—',
                'Cantidad': '{:,.4g}', 'Precio compra': '${:,.2f}', 'Precio actual': '${:,.2f}',
                'Invertido': '${:,.2f}', 'Valor actual': '${:,.2f}', 'Ganancia USD': '{:+,.2f}',
                'Ganancia %': '{:+.2f}%'}, na_rep='—')
            estilo = _mapear(estilo, _color_variacion, ['Ganancia USD', 'Ganancia %'])
            st.dataframe(estilo, hide_index=True, width='stretch')

        mostrar_montecarlo(resumen)
    else:
        st.info("Agrega tus compras en la tabla de arriba para ver el valor, la ganancia y la distribución "
                "de tu cartera. El simulador de abajo funciona aunque todavía no tengas compras.")

    seccion_ventas()

    # --- Simulador de compra ---
    with st.container(border=True):
        titulo_seccion("Simulador de compra",
                       "Simula comprar un ticker al precio de la fecha de consulta y cómo cambiaría tu "
                       "ganancia si después su precio sube o baja.")
        opciones = list(dict.fromkeys(list(tickers) + st.session_state.etf_list + st.session_state.stock_list))
        c1, c2, c3 = st.columns(3)
        ticker_sim = c1.selectbox("Ticker (elige o escribe uno)", opciones, index=0 if opciones else None,
                                  accept_new_options=True, key='sim_ticker')
        if ticker_sim:
            ticker_sim = str(ticker_sim).strip().upper()
            precio_hoy = precios.get(ticker_sim)
            if precio_hoy is None:
                precio_hoy = precios_recientes((ticker_sim,))[0].get(ticker_sim)
            cantidad_sim = c2.number_input("Cantidad", min_value=0.0, value=1.0, step=1.0, key='sim_cantidad')
            precio_sim = c3.number_input("Precio de compra (USD)", min_value=0.0,
                                         value=float(precio_hoy or 0.0), step=1.0, format='%.2f',
                                         key=f'sim_precio_{ticker_sim}',
                                         help="Por defecto, el último precio disponible a la fecha de consulta.")
            if precio_hoy is None:
                st.warning(f"No se encontró precio para {ticker_sim}; ingresa el precio a mano.")
            variacion = st.slider(f"Si el precio de {ticker_sim} cambia (%)", min_value=-50, max_value=100,
                                  value=0, step=1, key='sim_variacion')

            if cantidad_sim > 0 and precio_sim > 0:
                sim = pf.simular_compra(lotes, ticker_sim, cantidad_sim, precio_sim, variacion)
                sin, con = sim['sin_compra'], sim['con_compra']
                mostrar_kpis([
                    ("Monto de la compra", _usd(sim['monto']), f"{cantidad_sim:,.4g} × {_usd(precio_sim)}"),
                    ("Ganancia de la compra", _usd(sim['ganancia_compra'], signo=True),
                     f"con {variacion:+d}% en {ticker_sim}"),
                    ("Ganancia total", _usd(con['ganancia'], signo=True),
                     f"sin comprar: {_usd(sin['ganancia'], signo=True)} · Δ {_usd(sim['delta_ganancia'], signo=True)}"),
                    (f"Peso de {ticker_sim}", _pct(con['peso_ticker_pct'], signo=False),
                     f"antes: {_pct(sin['peso_ticker_pct'], signo=False)}"),
                ])
                comparacion = pd.DataFrame({
                    'Concepto': ['Invertido', 'Valor', 'Ganancia USD', 'Ganancia %',
                                 f'Peso de {ticker_sim}', f'Cantidad de {ticker_sim}',
                                 f'Precio promedio de {ticker_sim}'],
                    'Sin comprar': [_usd(sin['costo']), _usd(sin['valor']), _usd(sin['ganancia'], signo=True),
                                    _pct(sin['ganancia_pct']), _pct(sin['peso_ticker_pct'], signo=False),
                                    f"{sin['cantidad_ticker']:,.4g}", _usd(sin['precio_promedio_ticker'])],
                    'Comprando': [_usd(con['costo']), _usd(con['valor']), _usd(con['ganancia'], signo=True),
                                  _pct(con['ganancia_pct']), _pct(con['peso_ticker_pct'], signo=False),
                                  f"{con['cantidad_ticker']:,.4g}", _usd(con['precio_promedio_ticker'])],
                })
                st.write("")
                st.dataframe(comparacion, hide_index=True, width='stretch')
                st.caption(f"Ambas columnas suponen que {ticker_sim} cambia {variacion:+d}% desde "
                           f"{_usd(precio_sim)}. La simulación no se guarda.")


def mostrar():
    """Pide la clave (si está configurada en los secrets) y muestra el portafolio."""
    clave_requerida = clave_portafolio()
    if clave_requerida and not st.session_state.get('portafolio_ok'):
        with st.form('form_clave_portafolio'):
            intento = st.text_input("Clave del portafolio", type='password')
            if st.form_submit_button("Entrar"):
                if hmac.compare_digest(intento.encode(), str(clave_requerida).encode()):
                    st.session_state.portafolio_ok = True
                    st.rerun()
                else:
                    st.error("Clave incorrecta.")
    else:
        mostrar_portafolio()
