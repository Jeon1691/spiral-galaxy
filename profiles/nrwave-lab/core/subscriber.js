// SPDX-License-Identifier: GPL-2.0-only
// Public synthetic test vector from profiles/ran-5g/topology.example.json.
// Executed once against the fresh, disposable, loopback-only lab database.
const rate = {value: NumberInt(1000000000), unit: NumberInt(0)};
const ambr = {downlink: rate, uplink: rate};
db.subscribers.insertOne({
  schema_version: NumberInt(1),
  imsi: '001010000000001',
  security: {
    k: '465B5CE8B199B49FAA5F0A2EE238A6BC',
    opc: 'E8ED289DEBA952E4283B54E88E6183CA',
    op: null, amf: '8000',
  },
  ambr,
  slice: [{
    sst: NumberInt(1), default_indicator: true,
    session: [{
      name: 'internet', type: NumberInt(1), ambr,
      qos: {
        index: NumberInt(9),
        arp: {priority_level: NumberInt(8), pre_emption_capability: NumberInt(1), pre_emption_vulnerability: NumberInt(2)},
      },
      pcc_rule: [],
    }],
  }],
  access_restriction_data: 32, network_access_mode: 0, subscriber_status: 0,
  operator_determined_barring: 0, subscribed_rau_tau_timer: 12,
});
