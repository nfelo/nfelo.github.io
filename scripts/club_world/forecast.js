  function decodeWorld(data) {
    const bytes = Uint8Array.from(atob(data.draws), char => char.charCodeAt(0));
    const buffer = new DataView(bytes.buffer);
    data.samples = new Float32Array(bytes.length / 4);
    for (let i = 0; i < data.samples.length; i++) data.samples[i] = buffer.getFloat32(4*i, true);
    data.ids = new Map(data.keys.map((value,i) => [value,i]));
    return data;
  }

  function worldForecast(data, home, away, advantage, day) {
    const h = data.ids.get(home), a = data.ids.get(away);
    if (h === undefined || a === undefined || h === a || day < data.cut) throw new Error("Invalid current matchup");
    const rh = data.region[h], ra = data.region[a], n = data.draw_count;
    const mean = data.mu[h] - data.mu[a] + advantage;
    let variance = data.drift*(2*day - data.last[h] - data.last[a]);
    variance += data.cov[rh][rh] + data.cov[ra][ra] - 2*data.cov[rh][ra];
    for (let j = 0; j < n; j++) variance += (data.samples[h*n+j] - data.samples[a*n+j])**2 / n;
    const sd = Math.sqrt(Math.max(0, variance)), out = [0,0,0];
    for (let j = 0; j < data.nodes.length; j++) {
      const p = 1/(1 + 10**(-(mean + sd*data.nodes[j])/400)), q = 1 - p, w = data.weights[j];
      out[0] += w*p*(1-.57*q);
      out[1] += w*1.14*p*q;
      out[2] += w*q*(1-.57*p);
    }
    return out;
  }
