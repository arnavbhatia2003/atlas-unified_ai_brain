/**
 * Bundled Riverbend seed data for demo mode.
 *
 * lib/api.ts serves these fixtures when the backend cannot be reached at
 * all (network error), so the hosted frontend still shows what Atlas looks
 * like before a visitor connects their own backend. The data mirrors
 * demo/data/ in the repository: the same records demo/seed_data.py loads
 * into a real backend, plus the four demo documents. Sample data only;
 * any successful real API response turns demo mode off.
 */
import type {
  AssetDoc,
  AssetSource,
  AssetSummary,
  Connector,
  DocumentParse,
  GraphData,
  GraphLink,
  GraphNode,
  HistoryItem,
  HistoryRun,
  Overview,
  ReviewItem,
} from './types'
import type { Conversation, ConversationSummary } from './api'

const SEEDED_AT = '2026-11-30T06:00:00Z'

interface DemoRecord {
  record_id: string
  connector: string
  relation: string
  captured_at: string | null
  fields: Record<string, unknown>
  text: string
}

interface DemoAsset {
  unified_id: string
  tag: string
  asset_name: string
  serial: string
  location: string
  needs_review: boolean
  review_reason: string
  fixed_asset_no?: string
  records: DemoRecord[]
}

const CONNECTOR_DESCRIPTIONS: Record<string, string> = {
  'Plant Asset Register': 'Master asset register and equipment catalog',
  'CMMS Work Orders': 'CMMS work order history (Maximo)',
  'SCADA Incident Log': 'SCADA incident and failure log',
  'Network and Process Topology': 'Network topology and dependency map',
  'Compliance Register': 'Compliance and permit register of audit rules',
  'Historian Sensor Readings': 'Process historian sensor telemetry readings',
  'ERP Fixed Assets': 'ERP fixed-asset crosswalk',
}

function rec(
  record_id: string,
  connector: string,
  relation: string,
  captured_at: string | null,
  fields: Record<string, unknown>,
  text: string,
): DemoRecord {
  return { record_id, connector, relation, captured_at, fields, text }
}

const DEMO_ASSETS: DemoAsset[] = [
  {
    unified_id: 'p-101', tag: 'P-101', asset_name: 'Feed pump P-101, Grundfos CR 64-2 on Line 3',
    serial: 'SN-GF-4471', location: 'Line 3', needs_review: false, review_reason: '', fixed_asset_no: 'FA-88001',
    records: [
      rec('AR-P101', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Feed pump P-101, Grundfos CR 64-2 on Line 3', serial_number: 'SN-GF-4471', asset_tag: 'P-101', manufacturer: 'Grundfos', model: 'CR 64-2', location: 'Line 3', criticality: 'A' },
        'Feed pump P-101, Grundfos CR 64-2 on Line 3'),
      rec('WO-2001', 'CMMS Work Orders', 'work order', '2026-10-15',
        { asset_tag: 'P-101', serial_number: 'SN-GF-4471', rule_id: 'RULE-VIB-Q', status: 'completed', completion_date: '2026-10-15' },
        'Quarterly vibration survey on feed pump P-101: DE bearing 3.1 mm/s RMS, NDE 2.4 mm/s RMS'),
      rec('WO-2002', 'CMMS Work Orders', 'work order', '2026-05-12',
        { asset_tag: 'P-101', serial_number: 'SN-GF-4471', status: 'completed', completion_date: '2026-05-12' },
        'Replaced mechanical seal and realigned coupling on feed pump P-101 to 0.04 mm'),
      rec('WO-2003', 'CMMS Work Orders', 'work order', '2026-07-02',
        { asset_tag: 'P-101', serial_number: 'SN-GF-4471', status: 'completed', completion_date: '2026-07-02' },
        'Regreased M-101 bearings after vibration alarm; 15 g DE, 10 g NDE'),
      rec('INC-1', 'SCADA Incident Log', 'incident', '2026-07-01',
        { serial_number: 'SN-GF-4471', date: '2026-07-01', component: 'bearing', sensors: 'vibration, bearing_temp' },
        'Vibration alarm on the feed pump: DE bearing 7.4 mm/s RMS and TT-110 bearing temperature 92 degC; discharge flow fell 18 % over two hours'),
      rec('INC-2', 'SCADA Incident Log', 'incident', '2026-07-03',
        { serial_number: 'SN-GF-4471', date: '2026-07-03', component: 'lubrication' },
        'Follow-up check after regreasing: vibration 2.9 mm/s RMS and bearing temperature 64 degC, back to normal; no action required'),
      rec('TOPO-1', 'Network and Process Topology', 'depends on', null,
        { asset_tag: 'P-101', serial_number: 'SN-GF-4471', depends_on: 'M-101' },
        'Feed pump P-101 is driven by motor M-101'),
      rec('REG-1', 'Compliance Register', 'compliance rule', null,
        { asset_tag: 'P-101', serial_number: 'SN-GF-4471', rule_id: 'RULE-VIB-Q', interval_days: 90 },
        'Rotating equipment must complete a documented vibration survey every 90 days'),
      rec('FA-88001', 'ERP Fixed Assets', 'fixed asset', '2019-03-14',
        { fixed_asset_no: 'FA-88001', serial_number: 'SN-GF-4471', name: 'Pump, centrifugal, Line 3 feed', cost_centre: 'CC-310', acquired: '2019-03-14' },
        'Pump, centrifugal, Line 3 feed'),
    ],
  },
  {
    unified_id: 'm-101', tag: 'M-101', asset_name: 'Pump motor M-101, ABB M3BP 160, 15 kW',
    serial: 'SN-ABB-77120', location: 'Line 3', needs_review: false, review_reason: '',
    records: [
      rec('AR-M101', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Pump motor M-101, ABB M3BP 160, 15 kW', serial_number: 'SN-ABB-77120', asset_tag: 'M-101', manufacturer: 'ABB', model: 'M3BP 160', location: 'Line 3', criticality: 'A' },
        'Pump motor M-101, ABB M3BP 160, 15 kW'),
    ],
  },
  {
    unified_id: 'tt-110', tag: 'TT-110', asset_name: 'Bearing thermocouple TT-110 (type K) on P-101',
    serial: 'SN-TC-0931', location: 'Line 3', needs_review: false, review_reason: '',
    records: [
      rec('AR-TT110', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Bearing thermocouple TT-110 (type K) on P-101', serial_number: 'SN-TC-0931', asset_tag: 'TT-110', manufacturer: 'Omega', model: 'KQXL', location: 'Line 3', criticality: 'B' },
        'Bearing thermocouple TT-110 (type K) on P-101'),
      rec('TOPO-2', 'Network and Process Topology', 'depends on', null,
        { asset_tag: 'TT-110', serial_number: 'SN-TC-0931', depends_on: 'P-101' },
        'Thermocouple TT-110 measures the P-101 drive-end bearing'),
      rec('HIST-1', 'Historian Sensor Readings', 'sensor reading', '2026-07-01T06:00:00Z',
        { asset_tag: 'TT-110', serial_number: 'SN-TC-0931', timestamp: '2026-07-01T06:00:00Z', signal: 'bearing_temp_degC', value: 68 },
        'TT-110 bearing temperature reading, normal'),
      rec('HIST-2', 'Historian Sensor Readings', 'sensor reading', '2026-07-01T09:00:00Z',
        { asset_tag: 'TT-110', serial_number: 'SN-TC-0931', timestamp: '2026-07-01T09:00:00Z', signal: 'bearing_temp_degC', value: 92 },
        'TT-110 bearing temperature reading above the 85 degC alarm'),
    ],
  },
  {
    unified_id: 'c-301', tag: 'C-301', asset_name: 'Air compressor C-301, Atlas Copco GA 37',
    serial: 'SN-AC-30117', location: 'Utilities', needs_review: false, review_reason: '',
    records: [
      rec('AR-C301', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Air compressor C-301, Atlas Copco GA 37', serial_number: 'SN-AC-30117', asset_tag: 'C-301', manufacturer: 'Atlas Copco', model: 'GA 37', location: 'Utilities', criticality: 'A' },
        'Air compressor C-301, Atlas Copco GA 37'),
      rec('WO-2009', 'CMMS Work Orders', 'work order', '2026-08-20',
        { asset_tag: 'C-301', serial_number: 'SN-AC-30117', rule_id: 'RULE-COMP-SERVICE', status: 'completed', completion_date: '2026-08-20' },
        'Compressor C-301 service: oil, oil filter and air filter changed'),
      rec('INC-4', 'SCADA Incident Log', 'incident', '2026-11-20',
        { asset_tag: 'C-301', serial_number: 'SN-AC-30117', date: '2026-11-20', component: 'unloader valve', sensors: 'discharge_pressure' },
        'Compressor C-301 did not unload at 9.5 bar; high discharge pressure trip after 6 minutes'),
      rec('REG-6', 'Compliance Register', 'compliance rule', null,
        { asset_tag: 'C-301', serial_number: 'SN-AC-30117', rule_id: 'RULE-COMP-SERVICE', interval: 'every 4,000 running hours' },
        'Air compressors must be serviced every 4,000 running hours'),
    ],
  },
  {
    unified_id: 'pv-201', tag: 'PV-201', asset_name: 'Compressed air receiver PV-201, 2000 L, PS 11 bar',
    serial: 'SN-PV-2019-044', location: 'Utilities', needs_review: false, review_reason: '', fixed_asset_no: 'FA-88002',
    records: [
      rec('AR-PV201', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Compressed air receiver PV-201, 2000 L, PS 11 bar', serial_number: 'SN-PV-2019-044', asset_tag: 'PV-201', manufacturer: 'Boge', model: 'LBV 2000', location: 'Utilities', criticality: 'A' },
        'Compressed air receiver PV-201, 2000 L, PS 11 bar'),
      rec('WO-2004', 'CMMS Work Orders', 'work order', '2024-09-10',
        { asset_tag: 'PV-201', serial_number: 'SN-PV-2019-044', rule_id: 'RULE-PSSR-EXAM', status: 'completed', completion_date: '2024-09-10' },
        'Written scheme examination of air receiver PV-201 by the competent person; no defects'),
      rec('INC-3', 'SCADA Incident Log', 'incident', '2026-11-20',
        { asset_tag: 'PV-201', serial_number: 'SN-PV-2019-044', date: '2026-11-20', component: 'relief valve', sensors: 'receiver_pressure' },
        'Relief valve PRV-201 lifted on receiver PV-201 at 10.6 bar, below its 11 bar set point; receiver pressure had climbed above the 10 bar safe operating limit'),
      rec('TOPO-3', 'Network and Process Topology', 'depends on', null,
        { asset_tag: 'PV-201', serial_number: 'SN-PV-2019-044', depends_on: 'C-301' },
        'Air receiver PV-201 is charged by compressor C-301'),
      rec('REG-2', 'Compliance Register', 'compliance rule', null,
        { asset_tag: 'PV-201', serial_number: 'SN-PV-2019-044', rule_id: 'RULE-PSSR-EXAM', interval_months: 24 },
        'Pressure vessels must be examined under the written scheme of examination every 24 months'),
      rec('HIST-3', 'Historian Sensor Readings', 'sensor reading', '2026-11-20T14:05:00Z',
        { asset_tag: 'PV-201', serial_number: 'SN-PV-2019-044', timestamp: '2026-11-20T14:05:00Z', signal: 'receiver_pressure_bar', value: 10.6 },
        'PV-201 receiver pressure reading above the 10 bar safe operating limit'),
      rec('FA-88002', 'ERP Fixed Assets', 'fixed asset', '2019-06-01',
        { fixed_asset_no: 'FA-88002', serial_number: 'SN-PV-2019-044', name: 'Air receiver 2000 litre', cost_centre: 'CC-900', acquired: '2019-06-01' },
        'Air receiver 2000 litre'),
    ],
  },
  {
    unified_id: 'prv-201', tag: 'PRV-201', asset_name: 'Pressure relief valve PRV-201 on receiver PV-201, set 11 bar',
    serial: 'SN-LES-55810', location: 'Utilities', needs_review: false, review_reason: '',
    records: [
      rec('AR-PRV201', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Pressure relief valve PRV-201 on receiver PV-201, set 11 bar', serial_number: 'SN-LES-55810', asset_tag: 'PRV-201', manufacturer: 'LESER', model: '441', location: 'Utilities', criticality: 'A' },
        'Pressure relief valve PRV-201 on receiver PV-201, set 11 bar'),
      rec('WO-2005', 'CMMS Work Orders', 'work order', '2025-12-05',
        { asset_tag: 'PRV-201', serial_number: 'SN-LES-55810', rule_id: 'RULE-PRV-TEST', status: 'completed', completion_date: '2025-12-05' },
        'Bench test of relief valve PRV-201; lifted at 11.0 bar, reseated at 10.2 bar'),
      rec('TOPO-4', 'Network and Process Topology', 'depends on', null,
        { asset_tag: 'PRV-201', serial_number: 'SN-LES-55810', depends_on: 'PV-201' },
        'Relief valve PRV-201 protects air receiver PV-201'),
      rec('REG-3', 'Compliance Register', 'compliance rule', null,
        { asset_tag: 'PRV-201', serial_number: 'SN-LES-55810', rule_id: 'RULE-PRV-TEST', interval_months: 12 },
        'Pressure relief valves must be bench tested every 12 months'),
    ],
  },
  {
    unified_id: 'db-prod-02', tag: 'db-prod-02', asset_name: 'Database server db-prod-02, Dell PowerEdge R760',
    serial: 'SN-DELL-9K2Q', location: 'DC-East A14', needs_review: false, review_reason: '', fixed_asset_no: 'FA-91010',
    records: [
      rec('AR-DB02', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Database server db-prod-02, Dell PowerEdge R760', serial_number: 'SN-DELL-9K2Q', asset_tag: 'db-prod-02', manufacturer: 'Dell', model: 'PowerEdge R760', location: 'DC-East A14', criticality: 'A' },
        'Database server db-prod-02, Dell PowerEdge R760'),
      rec('WO-2006', 'CMMS Work Orders', 'work order', null,
        { asset_tag: 'db-prod-02', serial_number: 'SN-DELL-9K2Q', rule_id: 'RULE-PATCH-Q', status: 'open', due_date: '2026-12-15' },
        'Quarterly security patching of db-prod-02 scheduled'),
      rec('INC-5', 'SCADA Incident Log', 'incident', '2026-11-24',
        { asset_tag: 'db-prod-02', serial_number: 'SN-DELL-9K2Q', date: '2026-11-24', sensors: 'packet_loss, rtt_ms' },
        'Intermittent packet loss and round-trip latency above 300 ms to db-prod-02 during peak hours; CPU, memory and disk all within normal range'),
      rec('TOPO-5', 'Network and Process Topology', 'depends on', null,
        { asset_tag: 'db-prod-02', serial_number: 'SN-DELL-9K2Q', depends_on: 'sw-core-7' },
        'db-prod-02 sits behind and depends on core aggregation switch sw-core-7'),
      rec('REG-4', 'Compliance Register', 'compliance rule', null,
        { asset_tag: 'db-prod-02', serial_number: 'SN-DELL-9K2Q', rule_id: 'RULE-PATCH-Q', frequency: 'quarterly' },
        'Production database servers must complete security patching every quarter'),
      rec('FA-91010', 'ERP Fixed Assets', 'fixed asset', '2025-01-20',
        { fixed_asset_no: 'FA-91010', serial_number: 'SN-DELL-9K2Q', name: 'Server, rack, database production 02', cost_centre: 'CC-IT2', acquired: '2025-01-20' },
        'Server, rack, database production 02'),
    ],
  },
  {
    unified_id: 'sw-core-7', tag: 'sw-core-7', asset_name: 'Core aggregation switch sw-core-7, Cisco Nexus 9300',
    serial: 'SN-CSCO-3311', location: 'DC-East A01', needs_review: false, review_reason: '',
    records: [
      rec('AR-SW07', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'Core aggregation switch sw-core-7, Cisco Nexus 9300', serial_number: 'SN-CSCO-3311', asset_tag: 'sw-core-7', manufacturer: 'Cisco', model: 'Nexus 9300', location: 'DC-East A01', criticality: 'A' },
        'Core aggregation switch sw-core-7, Cisco Nexus 9300'),
      rec('INC-6', 'SCADA Incident Log', 'incident', '2026-11-24',
        { asset_tag: 'sw-core-7', serial_number: 'SN-CSCO-3311', date: '2026-11-24', component: 'uplink port', sensors: 'link_state, crc_errors' },
        'Uplink port Eth1/49 flapping on core switch sw-core-7 with repeated interface resets and rising CRC errors'),
      rec('TOPO-6', 'Network and Process Topology', 'depends on', null,
        { asset_tag: 'sw-core-7', serial_number: 'SN-CSCO-3311', depends_on: 'UPS-1' },
        'Core switch sw-core-7 is powered from UPS-1'),
      rec('HIST-4', 'Historian Sensor Readings', 'sensor reading', '2026-11-24T18:30:00Z',
        { asset_tag: 'sw-core-7', serial_number: 'SN-CSCO-3311', timestamp: '2026-11-24T18:30:00Z', signal: 'crc_errors_per_min', value: 412 },
        'sw-core-7 Eth1/49 CRC error rate reading'),
    ],
  },
  {
    unified_id: 'ups-1', tag: 'UPS-1', asset_name: 'UPS-1, APC Galaxy VS 40 kVA, feeds rack row A',
    serial: 'SN-APC-6602', location: 'DC-East plant room', needs_review: false, review_reason: '',
    records: [
      rec('AR-UPS1', 'Plant Asset Register', 'registered asset', null,
        { asset_name: 'UPS-1, APC Galaxy VS 40 kVA, feeds rack row A', serial_number: 'SN-APC-6602', asset_tag: 'UPS-1', manufacturer: 'APC', model: 'Galaxy VS', location: 'DC-East plant room', criticality: 'A' },
        'UPS-1, APC Galaxy VS 40 kVA, feeds rack row A'),
      rec('WO-2007', 'CMMS Work Orders', 'work order', '2026-11-02',
        { asset_tag: 'UPS-1', serial_number: 'SN-APC-6602', rule_id: 'RULE-UPS-BATT', status: 'completed', completion_date: '2026-11-02' },
        'UPS-1 battery autonomy test passed, 14 minutes at 60 % load'),
      rec('WO-2008', 'CMMS Work Orders', 'work order', '2026-11-02',
        { asset_tag: 'UPS-1', serial_number: 'SN-APC-6602', rule_id: 'RULE-UPS-BATT', status: 'cancelled', completion_date: '2026-11-02' },
        'UPS-1 battery autonomy test cancelled; contractor not on site'),
      rec('INC-7', 'SCADA Incident Log', 'incident', '2026-11-24',
        { asset_tag: 'UPS-1', serial_number: 'SN-APC-6602', date: '2026-11-24', component: 'input supply' },
        'UPS-1 transferred to battery for 40 seconds during a utility voltage dip, then returned to mains'),
      rec('REG-5', 'Compliance Register', 'compliance rule', null,
        { asset_tag: 'UPS-1', serial_number: 'SN-APC-6602', rule_id: 'RULE-UPS-BATT', interval_days: 180 },
        'UPS battery autonomy must be tested every 180 days'),
    ],
  },
  {
    unified_id: 'p-101b', tag: 'P-101B', asset_name: 'Feed pump Line 3 (spare unit)',
    serial: 'SN-GF-5120', location: 'Line 3', needs_review: true,
    review_reason: 'ERP fixed asset FA-88003 closely matches feed pump P-101 by name and tag, but the serial numbers differ (SN-GF-5120 vs SN-GF-4471).',
    fixed_asset_no: 'FA-88003',
    records: [
      rec('FA-88003', 'ERP Fixed Assets', 'fixed asset', '2021-02-09',
        { fixed_asset_no: 'FA-88003', serial_number: 'SN-GF-5120', name: 'Feed pump Line 3 (spare unit)', tag: 'P-101B', cost_centre: 'CC-310', acquired: '2021-02-09' },
        'Feed pump Line 3 (spare unit)'),
    ],
  },
]

const DEPENDS_ON: [string, string][] = [
  ['p-101', 'm-101'],
  ['tt-110', 'p-101'],
  ['pv-201', 'c-301'],
  ['prv-201', 'pv-201'],
  ['db-prod-02', 'sw-core-7'],
  ['sw-core-7', 'ups-1'],
]

function recordNodeType(recordId: string): GraphNode['type'] {
  if (recordId.startsWith('WO-')) return 'work_order'
  if (recordId.startsWith('INC-')) return 'failure'
  if (recordId.startsWith('REG-')) return 'rule'
  if (recordId.startsWith('HIST-')) return 'signal'
  return 'record'
}

function recordRelation(recordId: string): string {
  if (recordId.startsWith('WO-')) return 'HAS_WORK_ORDER'
  if (recordId.startsWith('INC-')) return 'HAS_INCIDENT'
  if (recordId.startsWith('REG-')) return 'GOVERNED_BY'
  if (recordId.startsWith('HIST-')) return 'MEASURED_BY'
  return 'RECORDED_FOR'
}

function buildGraph(): GraphData {
  const nodes: GraphNode[] = DEMO_ASSETS.map(a => ({ id: a.unified_id, type: 'asset', label: a.tag }))
  const links: GraphLink[] = DEPENDS_ON.map(([source, target]) => ({ source, target, relation: 'DEPENDS_ON', layer: 'physical' }))
  for (const asset of DEMO_ASSETS) {
    for (const r of asset.records) {
      if (r.record_id.startsWith('AR-') || r.record_id.startsWith('TOPO-') || r.record_id.startsWith('FA-')) continue
      nodes.push({ id: r.record_id, type: recordNodeType(r.record_id), label: r.record_id })
      links.push({ source: r.record_id, target: asset.unified_id, relation: recordRelation(r.record_id), layer: 'operational' })
    }
  }
  return { nodes, links, stats: { records: 45, relationships: links.length } }
}

const DEMO_GRAPH = buildGraph()

function graphFor(assetId?: string): GraphData {
  if (!assetId) return DEMO_GRAPH
  const keep = new Set<string>([assetId])
  for (const link of DEMO_GRAPH.links) {
    const s = typeof link.source === 'string' ? link.source : link.source.id
    const t = typeof link.target === 'string' ? link.target : link.target.id
    if (s === assetId) keep.add(t)
    if (t === assetId) keep.add(s)
  }
  const nodes = DEMO_GRAPH.nodes.filter(n => keep.has(n.id))
  const links = DEMO_GRAPH.links.filter(l => {
    const s = typeof l.source === 'string' ? l.source : l.source.id
    const t = typeof l.target === 'string' ? l.target : l.target.id
    return keep.has(s) && keep.has(t)
  })
  return { nodes, links, stats: DEMO_GRAPH.stats }
}

const DEMO_SUMMARIES: AssetSummary[] = DEMO_ASSETS.map(a => ({
  unified_id: a.unified_id,
  asset_name: a.asset_name,
  needs_review: a.needs_review,
  review_reason: a.review_reason,
  identifiers: [
    { concept: 'asset_tag', value: a.tag, is_primary: true },
    { concept: 'serial_number', value: a.serial, is_primary: false },
    ...(a.fixed_asset_no ? [{ concept: 'fixed_asset_no', value: a.fixed_asset_no, is_primary: false }] : []),
  ],
}))

const OPERATIONAL_LINKS = DEMO_GRAPH.links.filter(l => l.layer === 'operational').length

const DEMO_OVERVIEW: Overview = {
  review_open: 1,
  unified_assets: DEMO_ASSETS.length,
  assets_needing_review: 1,
  source_records: 45,
  edges_total: DEMO_GRAPH.links.length,
  edges_operational: OPERATIONAL_LINKS,
  recent_evidence: [
    { citation: 'INC-5', system: 'SCADA Incident Log', text: 'Intermittent packet loss and round-trip latency above 300 ms to db-prod-02 during peak hours; CPU, memory and disk all within normal range', unified_id: 'db-prod-02', ingested_at: '2026-11-24' },
    { citation: 'INC-6', system: 'SCADA Incident Log', text: 'Uplink port Eth1/49 flapping on core switch sw-core-7 with repeated interface resets and rising CRC errors', unified_id: 'sw-core-7', ingested_at: '2026-11-24' },
    { citation: 'HIST-4', system: 'Historian Sensor Readings', text: 'sw-core-7 Eth1/49 CRC error rate reading', unified_id: 'sw-core-7', ingested_at: '2026-11-24T18:30:00Z' },
    { citation: 'INC-3', system: 'SCADA Incident Log', text: 'Relief valve PRV-201 lifted on receiver PV-201 at 10.6 bar, below its 11 bar set point; receiver pressure had climbed above the 10 bar safe operating limit', unified_id: 'pv-201', ingested_at: '2026-11-20' },
  ],
}

const DEMO_CONNECTORS: Connector[] = [
  { id: 1, name: 'Plant Asset Register', description: CONNECTOR_DESCRIPTIONS['Plant Asset Register'], kind: 'manual', documents: [], endpoint: null, status: 'synced', records: 9, last_synced_at: SEEDED_AT, last_result: { new: 9, updated: 0, skipped: 0, unified_assets: 10, edges: DEMO_GRAPH.links.length, review_items: 1 }, created_at: SEEDED_AT },
  { id: 2, name: 'CMMS Work Orders', description: CONNECTOR_DESCRIPTIONS['CMMS Work Orders'], kind: 'manual', documents: [], endpoint: null, status: 'synced', records: 9, last_synced_at: SEEDED_AT, last_result: { new: 9, updated: 0, skipped: 0 }, created_at: SEEDED_AT },
  { id: 3, name: 'SCADA Incident Log', description: CONNECTOR_DESCRIPTIONS['SCADA Incident Log'], kind: 'manual', documents: [], endpoint: null, status: 'synced', records: 7, last_synced_at: SEEDED_AT, last_result: { new: 7, updated: 0, skipped: 0 }, created_at: SEEDED_AT },
  { id: 4, name: 'Network and Process Topology', description: CONNECTOR_DESCRIPTIONS['Network and Process Topology'], kind: 'api', documents: [], endpoint: 'https://raw.githubusercontent.com/arnavbhatia2003/atlas-unified_ai_brain/main/demo/data/connectors/4-network-and-process-topology.json', status: 'synced', records: 6, last_synced_at: SEEDED_AT, last_result: { new: 6, updated: 0, skipped: 0 }, created_at: SEEDED_AT },
  { id: 5, name: 'Compliance Register', description: CONNECTOR_DESCRIPTIONS['Compliance Register'], kind: 'manual', documents: [], endpoint: null, status: 'synced', records: 6, last_synced_at: SEEDED_AT, last_result: { new: 6, updated: 0, skipped: 0 }, created_at: SEEDED_AT },
  { id: 6, name: 'Historian Sensor Readings', description: CONNECTOR_DESCRIPTIONS['Historian Sensor Readings'], kind: 'manual', documents: [], endpoint: null, status: 'synced', records: 4, last_synced_at: SEEDED_AT, last_result: { new: 4, updated: 0, skipped: 0 }, created_at: SEEDED_AT },
  { id: 7, name: 'ERP Fixed Assets', description: CONNECTOR_DESCRIPTIONS['ERP Fixed Assets'], kind: 'manual', documents: [], endpoint: null, status: 'synced', records: 4, last_synced_at: SEEDED_AT, last_result: { new: 4, updated: 0, skipped: 0, review_items: 1 }, created_at: SEEDED_AT },
]

function demoDoc(
  id: number, filename: string, title: string | null, page_count: number, passages: number,
  sha256: string, extraction: DocumentParse['extraction'],
): DocumentParse {
  return {
    id, filename, title, page_count, passages,
    indexed_passages: passages, embedded_passages: passages, semantic_index: 'ready',
    sha256, system: 'documents', doc_type: 'manual', parser: 'native',
    status: 'processed', error: null, parsed_at: SEEDED_AT, processed_at: SEEDED_AT,
    extraction, parse_warnings: [], text_quality_pages: [], unreadable_pages: [],
  }
}

const DEMO_DOCUMENTS: DocumentParse[] = [
  demoDoc(1, 'riverbend-line3-maintenance-manual.pdf', 'Riverbend Line 3 and Utilities Maintenance Manual', 3, 9,
    '8e35c3549f55e693f2f8273fdcf4ce1948c32502f57a06e581915fa93900a4b2', { status: 'done', records: 9 }),
  demoDoc(2, 'hse-pressure-acop.pdf', 'Safety of pressure systems: Pressure Systems Safety Regulations 2000. Approved Code of Practice L122', 69, 212,
    'b3f0f7218b0c21e426059cf6103410733a96bc36154583dd84d08f4e7629ac83', null),
  demoDoc(3, 'hse-pressure-guide.pdf', 'Pressure systems at work: A brief guide to safety INDG261', 5, 17,
    '120bb7faba451dee9b5fbfb9e4c8341b4fa2fcf0f9486e870d1b2675462cfde6', null),
  demoDoc(4, 'ni-sensor-measurements.pdf', null, 29, 96,
    '1c9cfb8339910ce00699faa599308e260ff893b2d4d45c628dbd76c84a72ea67', null),
]

const DEMO_REVIEW: ReviewItem[] = [
  {
    id: 1,
    kind: 'suggest_merge',
    payload: {},
    reason: 'ERP fixed asset FA-88003 "Feed pump Line 3 (spare unit)" (tag P-101B, serial SN-GF-5120) closely matches feed pump P-101 (serial SN-GF-4471) by name and tag, but the serial numbers differ. Confirm whether these are the same physical pump or a separate spare unit.',
    status: 'open',
    candidates: [
      {
        record_id: 'FA-88003', system: 'ERP Fixed Assets',
        text: 'Feed pump Line 3 (spare unit)',
        unified_id: 'p-101b', asset_name: 'Feed pump Line 3 (spare unit)',
        fields: { fixed_asset_no: 'FA-88003', serial_number: 'SN-GF-5120', tag: 'P-101B', cost_centre: 'CC-310', acquired: '2021-02-09' },
      },
      {
        record_id: 'AR-P101', system: 'Plant Asset Register',
        text: 'Feed pump P-101, Grundfos CR 64-2 on Line 3',
        unified_id: 'p-101', asset_name: 'Feed pump P-101, Grundfos CR 64-2 on Line 3',
        fields: { asset_tag: 'P-101', serial_number: 'SN-GF-4471', manufacturer: 'Grundfos', model: 'CR 64-2', location: 'Line 3' },
      },
    ],
  },
]

function findAsset(idOrTag: string): DemoAsset | undefined {
  const key = idOrTag.toLowerCase()
  return DEMO_ASSETS.find(a => a.unified_id === key || a.tag.toLowerCase() === key)
}

function demoAssetDoc(idOrTag: string): AssetDoc | undefined {
  const asset = findAsset(idOrTag)
  if (!asset) return undefined
  const sources: AssetSource[] = asset.records.map(r => ({
    record_id: r.record_id,
    system: r.connector,
    connector: r.connector,
    connector_description: CONNECTOR_DESCRIPTIONS[r.connector] ?? '',
    relation: r.relation,
    captured_at: r.captured_at,
    fields: r.fields,
    text: r.text,
  }))
  const related = asset.unified_id === 'p-101'
    ? [{ unified_id: 'p-101b', asset_name: 'Feed pump Line 3 (spare unit)', kind: 'similar' as const, via: 'name and tag similarity', confidence: 0.62 }]
    : asset.unified_id === 'p-101b'
      ? [{ unified_id: 'p-101', asset_name: 'Feed pump P-101, Grundfos CR 64-2 on Line 3', kind: 'similar' as const, via: 'name and tag similarity', confidence: 0.62 }]
      : []
  return {
    unified_id: asset.unified_id,
    title: asset.asset_name,
    type: 'asset',
    needs_review: asset.needs_review,
    review_reason: asset.review_reason,
    aliases: [
      { concept: 'asset_tag', value: asset.tag, sources: ['Plant Asset Register'] },
      { concept: 'serial_number', value: asset.serial, sources: ['Plant Asset Register'] },
      ...(asset.fixed_asset_no ? [{ concept: 'fixed_asset_no', value: asset.fixed_asset_no, sources: ['ERP Fixed Assets'] }] : []),
    ],
    sources,
    related_assets: related,
    citations: asset.records.map(r => r.record_id),
    markdown: `# ${asset.asset_name}\n\nTag ${asset.tag} · Serial ${asset.serial} · ${asset.location}\n\n${asset.records.length} source records from ${[...new Set(asset.records.map(r => r.connector))].join(', ')}.`,
  }
}

const SAMPLE_ANSWER = [
  'On 1 July 2026 the feed pump\'s drive-end bearing vibration reached 7.4 mm/s RMS and the TT-110 bearing temperature hit 92 °C, above the 85 °C alarm. Discharge flow fell 18 % over two hours [INC-1][HIST-2].',
  '',
  'The crew regreased the M-101 bearings (15 g drive-end, 10 g non-drive-end) the next day [WO-2003]. The follow-up check on 3 July showed vibration back to 2.9 mm/s RMS and bearing temperature at 64 °C, with no further action required [INC-2].',
  '',
  'This is a sample conversation from the Riverbend seed data. Connect your own backend to ask questions of your documents.',
].join('\n')

const DEMO_CONVERSATION_SUMMARY: ConversationSummary = {
  id: 'demo-conversation',
  title: 'Sample: why did P-101 trip?',
  scope: null,
  updated_at: SEEDED_AT,
}

const DEMO_CONVERSATION: Conversation = {
  ...DEMO_CONVERSATION_SUMMARY,
  turns: [
    { id: 1, role: 'user', content: 'Why did feed pump P-101 trip on 1 July 2026?', run_id: 'demo-run-1', result: null, run_status: 'done' },
    {
      id: 2, role: 'assistant', content: SAMPLE_ANSWER, run_id: 'demo-run-1', run_status: 'done',
      result: {
        intent: 'ask',
        answer_mode: 'llm',
        answer: SAMPLE_ANSWER,
        citations: [
          { id: 'INC-1', unified_id: 'p-101', system: 'SCADA Incident Log', similarity: null },
          { id: 'HIST-2', unified_id: 'tt-110', system: 'Historian Sensor Readings', similarity: null },
          { id: 'WO-2003', unified_id: 'p-101', system: 'CMMS Work Orders', similarity: null },
          { id: 'INC-2', unified_id: 'p-101', system: 'SCADA Incident Log', similarity: null },
        ],
        sources: [
          { n: 1, id: 'INC-1', label: 'SCADA Incident Log · INC-1', quote: 'Vibration alarm on the feed pump: DE bearing 7.4 mm/s RMS and TT-110 bearing temperature 92 degC; discharge flow fell 18 % over two hours', cited: true },
          { n: 2, id: 'HIST-2', label: 'Historian Sensor Readings · HIST-2', quote: 'TT-110 bearing temperature reading above the 85 degC alarm', cited: true },
          { n: 3, id: 'WO-2003', label: 'CMMS Work Orders · WO-2003', quote: 'Regreased M-101 bearings after vibration alarm; 15 g DE, 10 g NDE', cited: true },
          { n: 4, id: 'INC-2', label: 'SCADA Incident Log · INC-2', quote: 'Follow-up check after regreasing: vibration 2.9 mm/s RMS and bearing temperature 64 degC, back to normal; no action required', cited: true },
        ],
        searched: { documents: 1, record_systems: ['SCADA Incident Log', 'Historian Sensor Readings', 'CMMS Work Orders'], resolved_assets: ['p-101'] },
      },
    },
  ],
  runs: [{ id: 'demo-run-1', status: 'done', parent_id: null }],
}

const DEMO_HISTORY: HistoryItem[] = [
  {
    id: 1, kind: 'rca', question: 'Why did feed pump P-101 trip on 1 July 2026?', asset: 'P-101', rule: null,
    summary: 'Hypothesis: bearing lubrication starvation. Vibration and bearing temperature rose together and returned to normal after regreasing.',
    posture: null, resolved: true, created_at: SEEDED_AT,
  },
  {
    id: 2, kind: 'compliance', question: 'Inspection status for the pressure systems and rotating equipment', asset: null, rule: null,
    summary: 'One overdue examination (PV-201), one test due soon (PRV-201), one conflicting test record (UPS-1). Not legal certification.',
    posture: 'at_risk', resolved: true, created_at: SEEDED_AT,
  },
]

const DEMO_HISTORY_RUNS: Record<number, HistoryRun> = {
  1: {
    ...DEMO_HISTORY[0],
    result: {
      resolved: true,
      asset: {
        unified_id: 'p-101',
        facts: {
          unified_id: 'p-101', asset_name: 'Feed pump P-101, Grundfos CR 64-2 on Line 3',
          needs_review: false, review_reason: '',
          identifiers: { asset_tag: ['P-101'], serial_number: ['SN-GF-4471'] },
          source_records: ['AR-P101', 'WO-2001', 'WO-2002', 'WO-2003', 'INC-1', 'INC-2', 'TOPO-1', 'REG-1', 'FA-88001'],
        },
      },
      report: {
        generation_mode: 'llm',
        summary: 'The 1 July 2026 trip followed a bearing vibration and temperature excursion that cleared after regreasing. Hypotheses only; not a diagnosis.',
        hypotheses: [
          {
            cause: 'Bearing lubrication starvation on the pump drive end',
            claims: [
              { text: 'DE bearing vibration reached 7.4 mm/s RMS with bearing temperature at 92 degC.', support: [{ citation: 'INC-1', quote: 'DE bearing 7.4 mm/s RMS and TT-110 bearing temperature 92 degC' }], status: 'supported' },
              { text: 'After regreasing, vibration fell to 2.9 mm/s RMS and temperature to 64 degC.', support: [{ citation: 'INC-2', quote: 'vibration 2.9 mm/s RMS and bearing temperature 64 degC, back to normal' }], status: 'supported' },
            ],
            evidence: ['INC-1', 'HIST-2', 'WO-2003', 'INC-2'],
            confidence: 0.7,
          },
        ],
        contradictions: [],
        unresolved: ['Why lubricant was lost is not recorded; no seal inspection result is linked.'],
      },
      evidence_from: 'records',
    },
  },
  2: {
    ...DEMO_HISTORY[1],
    result: {
      as_of: '2026-11-30',
      scope: 'none',
      rule_id: null,
      asset: null,
      assessed_rule_links: 6,
      certification: 'Not legal certification.',
      obligations: [
        { id: 'REG-2', asset: 'PV-201', rule: 'RULE-PSSR-EXAM', status: 'overdue', interval: '24 months', last_completed: '2024-09-10', due: '2026-09-10', days: 81, reason: 'Written scheme examination due 2026-09-10; no completion recorded since.' },
        { id: 'REG-3', asset: 'PRV-201', rule: 'RULE-PRV-TEST', status: 'due_soon', interval: '12 months', last_completed: '2025-12-05', due: '2026-12-05', days: 5, reason: 'Bench test due within 14 days.' },
        { id: 'REG-1', asset: 'P-101', rule: 'RULE-VIB-Q', status: 'compliant', interval: '90 days', last_completed: '2026-10-15', due: '2027-01-13', days: 44, reason: 'Vibration survey completed 2026-10-15.' },
        { id: 'REG-5', asset: 'UPS-1', rule: 'RULE-UPS-BATT', status: 'conflicting', interval: '180 days', last_completed: '2026-11-02', due: null, days: null, reason: 'A completed test (WO-2007) and a cancelled test (WO-2008) are both recorded for 2026-11-02.' },
        { id: 'REG-4', asset: 'db-prod-02', rule: 'RULE-PATCH-Q', status: 'never_completed', interval: 'quarterly', last_completed: null, due: '2026-12-15', days: 15, reason: 'Patching work order WO-2006 is open; no completion recorded.' },
        { id: 'REG-6', asset: 'C-301', rule: 'RULE-COMP-SERVICE', status: 'unknown', interval: 'every 4,000 running hours', last_completed: '2026-08-20', due: null, days: null, reason: 'Interval is in running hours; no hour-meter reading is recorded.' },
      ],
      at_risk_assets: [
        { asset: 'PV-201', rule: 'RULE-PSSR-EXAM', reason: 'Overdue by 81 days' },
        { asset: 'PRV-201', rule: 'RULE-PRV-TEST', reason: 'Due in 5 days' },
      ],
      narrative: {
        generation_mode: 'table',
        summary: 'One overdue examination (PV-201), one bench test due soon (PRV-201), one conflicting test record (UPS-1), one obligation with no completion (db-prod-02) and one that cannot be assessed from dates (C-301).',
        posture: 'at_risk',
        contradictions: ['UPS-1 battery test is recorded as both completed and cancelled on 2026-11-02.'],
        unresolved: ['C-301 service interval needs running hours, which are not recorded.'],
      },
      evidence_from: 'records',
    },
  },
}

/** Resolve a GET path to its demo fixture, or undefined when demo mode has
 *  nothing for it (health is never faked). */
export function demoFixtureFor(path: string): unknown {
  const [pathname, query = ''] = path.split('?')
  const params = new URLSearchParams(query)
  switch (pathname) {
    case '/api/overview': return DEMO_OVERVIEW
    case '/api/assets': return DEMO_SUMMARIES
    case '/api/graph': return graphFor(params.get('asset') ?? undefined)
    case '/api/review': return DEMO_REVIEW
    case '/api/connectors': return DEMO_CONNECTORS
    case '/api/documents': return DEMO_DOCUMENTS
    case '/api/documents/figure-pages': return { pages: [], truncated: false }
    case '/api/runs': return { runs: [] }
    case '/api/conversations': return { conversations: [DEMO_CONVERSATION_SUMMARY] }
    case '/api/history': {
      const kind = params.get('kind')
      return kind ? DEMO_HISTORY.filter(h => h.kind === kind) : DEMO_HISTORY
    }
    default: break
  }
  if (pathname.startsWith('/api/asset/')) return demoAssetDoc(decodeURIComponent(pathname.slice('/api/asset/'.length)))
  if (pathname.startsWith('/api/conversations/')) {
    return pathname === `/api/conversations/${DEMO_CONVERSATION.id}` ? DEMO_CONVERSATION : undefined
  }
  if (pathname.startsWith('/api/history/')) {
    const id = Number(pathname.slice('/api/history/'.length))
    return DEMO_HISTORY_RUNS[id]
  }
  if (pathname.startsWith('/api/runs/')) return undefined
  return undefined
}
