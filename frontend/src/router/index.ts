import { createRouter, createWebHistory, type RouteRecordRaw } from 'vue-router'
import LayoutPublico from '@/layouts/LayoutPublico.vue'
import LayoutRol from '@/layouts/LayoutRol.vue'
import { INICIO_POR_ROL, useAuthStore, type Rol } from '@/stores/auth'

declare module 'vue-router' {
  interface RouteMeta {
    rol?: Rol
    publica?: boolean
    /** Título de una pantalla de detalle, para las migas de pan (grupo / sección / detalle) */
    titulo?: string
    /** 'completo': la sección usa todo el ancho (tablero de BI) en vez de la columna de lectura */
    ancho?: 'completo'
  }
}

const vistas = import.meta.glob('../views/**/*.vue')

/** Carga diferida de la vista; falla al construir el router si la vista no existe. */
function v(ruta: string) {
  const cargar = vistas[`../views/${ruta}.vue`]
  if (!cargar) throw new Error(`No existe la vista ${ruta}`)
  return cargar
}

function seccion(path: string, rol: Rol, hijos: RouteRecordRaw[]): RouteRecordRaw {
  return { path, component: LayoutRol, meta: { rol }, children: hijos.map((h) => ({ ...h, meta: { rol, ...h.meta } })) }
}

export const routes: RouteRecordRaw[] = [
  // Home y acceso, con el armazón público (cabecera con anclas y pie). E7 y E1/E15/E26/E29.
  {
    path: '/',
    component: LayoutPublico,
    meta: { publica: true },
    children: [
      { path: '', name: 'inicio', component: v('publico/Inicio'), meta: { publica: true } },
      { path: 'ingresar', name: 'ingresar', component: v('auth/Login'), meta: { publica: true } },
      { path: 'verificar', name: 'verificar', component: v('auth/Verificacion'), meta: { publica: true } },
      { path: 'cambiar-password', name: 'cambiar-password', component: v('auth/CambioPassword'), meta: { publica: true } },
      { path: 'registro', name: 'registro', component: v('auth/RegistroProfesional'), meta: { publica: true } },
    ],
  },
  {
    path: '/cuenta',
    component: LayoutRol,
    children: [{ path: 'password', name: 'cuenta-password', component: v('auth/CambioPassword'), meta: { titulo: 'Cambiar contraseña' } }],
  },

  seccion('/medico', 'MEDICO_TRATANTE', [
    { path: '', name: 'medico', component: v('medico/MisEstudios') },
    { path: 'pacientes', name: 'medico-pacientes', component: v('medico/Pacientes') },
    { path: 'pacientes/nuevo', name: 'medico-alta-paciente', component: v('medico/AltaPaciente') },
    { path: 'pacientes/:id(\\d+)', name: 'medico-ficha', component: v('medico/FichaPaciente'), props: true, meta: { titulo: 'Ficha del Paciente' } },
    { path: 'familias/:codigo(FAM-\\d{6})', name: 'medico-familia', component: v('medico/HistorialFamilia'), props: true, meta: { titulo: 'Historial de la familia' } },
    { path: 'estudios/nuevo', name: 'medico-alta-estudio', component: v('medico/AltaEstudio') },
    { path: 'estudios/:id(\\d+)', name: 'medico-estudio', component: v('medico/DetalleEstudio'), props: true, meta: { titulo: 'Estudio' } },
    { path: 'cupones', name: 'medico-cupones', component: v('medico/MisCupones') },
    { path: 'historias-compartidas', name: 'medico-historias-compartidas', component: v('medico/HistoriasCompartidas') },
    { path: 'historias-compartidas/:id(\\d+)', name: 'medico-historia-compartida', component: v('medico/HistoriaCompartida'), props: true, meta: { titulo: 'Historia clínica compartida' } },
    { path: 'cdss', name: 'medico-cdss', component: v('medico/SoporteCdss') },
  ]),

  seccion('/paciente', 'PACIENTE', [
    { path: '', name: 'paciente', component: v('paciente/MisEstudios') },
    { path: 'estudios/:id(\\d+)', name: 'paciente-estudio', component: v('paciente/DetalleEstudio'), props: true, meta: { titulo: 'Estudio' } },
    { path: 'estudios/:id(\\d+)/pagar', name: 'paciente-pagar', component: v('paciente/Pagar'), props: true, meta: { titulo: 'Pagar' } },
    { path: 'estudios/:id(\\d+)/reautorizacion', name: 'paciente-reautorizacion', component: v('paciente/Reautorizacion'), props: true, meta: { titulo: 'Reautorización' } },
    { path: 'estudios/:id(\\d+)/turno', name: 'paciente-turno', component: v('paciente/SacarTurno'), props: true, meta: { titulo: 'Sacar turno' } },
    { path: 'estudios/:id(\\d+)/mi-turno', name: 'paciente-mi-turno', component: v('paciente/MiTurno'), props: true, meta: { titulo: 'Mi turno' } },
    { path: 'estudios/:id(\\d+)/resultado', name: 'paciente-resultado', component: v('paciente/Resultado'), props: true, meta: { titulo: 'Resultado' } },
    { path: 'chatbot', name: 'paciente-chatbot', component: v('paciente/Chatbot') },
    { path: 'compartir-historia', name: 'paciente-compartir-historia', component: v('paciente/CompartirHistoria') },
  ]),

  seccion('/administrativo', 'ADMINISTRATIVO', [
    { path: '', name: 'administrativo', component: v('administrativo/Tablero') },
    { path: 'estudios/:id(\\d+)', name: 'admin-estudio', component: v('administrativo/DetalleEstudio'), props: true, meta: { titulo: 'Estudio' } },
    { path: 'presupuestos', name: 'admin-presupuestos', component: v('administrativo/EmitirPresupuesto') },
    { path: 'autorizaciones', name: 'admin-autorizaciones', component: v('administrativo/Autorizaciones') },
    { path: 'muestras', name: 'admin-muestras', component: v('administrativo/SeguirMuestra') },
    { path: 'lotes', name: 'admin-lotes', component: v('administrativo/Lotes') },
    { path: 'datos-crudos', name: 'admin-datos-crudos', component: v('administrativo/CargarDatosCrudos') },
    { path: 'reextracciones', name: 'admin-reextracciones', component: v('administrativo/NuevaExtraccion') },
    { path: 'finanzas', name: 'admin-finanzas', component: v('administrativo/RegistroFinanciero') },
  ]),

  seccion('/transportista', 'TRANSPORTISTA', [
    { path: '', name: 'transportista', component: v('transportista/OrdenDelDia') },
    { path: 'paradas/:id(\\d+)', name: 'transportista-recolectar', component: v('transportista/Recolectar'), props: true, meta: { titulo: 'Recolectar' } },
    { path: 'llegada', name: 'transportista-llegada', component: v('transportista/ConfirmarLlegada') },
  ]),

  seccion('/bioinformatico', 'BIOINFORMATICO', [
    { path: '', name: 'bioinformatico', component: v('bioinformatico/Pendientes') },
    { path: 'mis-estudios', name: 'bio-mis-estudios', component: v('bioinformatico/MisEstudios') },
    { path: 'estudios/:id(\\d+)', name: 'bio-variantes', component: v('bioinformatico/CargarVariantes'), props: true, meta: { titulo: 'Cargar variantes' } },
  ]),

  seccion('/gerente', 'GERENTE_MEDICO', [
    { path: '', name: 'gerente', component: v('gerente/Patologias') },
    { path: 'cdss', name: 'gerente-cdss', component: v('gerente/Cdss') },
    { path: 'cupones', name: 'gerente-cupones', component: v('gerente/Cupones') },
  ]),

  // Tablero de BI del Gerente Médico (lee el DW con /api/bi). Filtros y drill down en la query string.
  seccion('/bi', 'GERENTE_MEDICO', [
    {
      path: '',
      component: () => import('@/modules/bi/components/BiLayout.vue'),
      meta: { ancho: 'completo' },
      children: [
        { path: '', name: 'bi', redirect: { name: 'bi-pulso' } },
        { path: 'pulso', name: 'bi-pulso', component: () => import('@/modules/bi/pages/PulsoPage.vue'), meta: { titulo: 'Pulso' } },
        { path: 'cuellos', name: 'bi-cuellos', component: () => import('@/modules/bi/pages/CuellosPage.vue'), meta: { titulo: 'Cuellos de botella' } },
        { path: 'plata', name: 'bi-plata', component: () => import('@/modules/bi/pages/PlataPage.vue'), meta: { titulo: 'Plata' } },
        { path: 'logistica', name: 'bi-logistica', component: () => import('@/modules/bi/pages/LogisticaPage.vue'), meta: { titulo: 'Logística y calidad' } },
        { path: 'diagnostico', name: 'bi-diagnostico', component: () => import('@/modules/bi/pages/DiagnosticoPage.vue'), meta: { titulo: 'Diagnóstico' } },
        { path: 'modelo', name: 'bi-modelo', component: () => import('@/modules/bi/pages/ModeloPage.vue'), meta: { titulo: 'Cómo está hecho' } },
      ],
    },
  ]),

  { path: '/:pathMatch(.*)*', redirect: '/' },
]

/** Con hash (#sede, #preguntas…), baja a esa sección del home dejando lugar para la cabecera fija. */
function scrollBehavior(to: { hash: string }) {
  if (to.hash) {
    const reducido = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    return { el: to.hash, top: 84, behavior: reducido ? ('auto' as const) : ('smooth' as const) }
  }
  return { top: 0 }
}

export const router = createRouter({ history: createWebHistory(), routes, scrollBehavior })

/** Guarda: rutas privadas requieren sesión; cada sección, su rol. */
router.beforeEach(async (to) => {
  const auth = useAuthStore()
  await auth.restaurar()
  if (to.meta.publica) {
    if (auth.autenticado && to.name === 'ingresar') return auth.inicio
    return true
  }
  if (!auth.autenticado) return { name: 'ingresar', query: { volver: to.fullPath } }
  if (to.meta.rol && to.meta.rol !== auth.rol) return auth.rol ? INICIO_POR_ROL[auth.rol] : '/ingresar'
  return true
})