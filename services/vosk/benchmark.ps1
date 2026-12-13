# Offline benchmark. PowerShell 7 on Windows with an installed en-US Zira voice.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000, 16, 1)
$words = @('apple','book','cat','dog','water','school','house','tree',
    'friend','orange','teacher','beautiful','computer','library','weather','breakfast',
    'think','ship','sheep','world','three','red','blue','green',
    'good morning','ice cream','thank you','take care','new york','bus stop','look up','next week')
$samples = [ordered]@{}
try {
    $voice.SelectVoice('Microsoft Zira Desktop')
    foreach ($word in $words) {
        $stream = [System.IO.MemoryStream]::new()
        $voice.SetOutputToAudioStream($stream, $format)
        $voice.Speak($word)
        $voice.SetOutputToNull()
        $samples[$word] = [Convert]::ToBase64String($stream.ToArray())
        $stream.Dispose()
    }
} finally {
    $voice.Dispose()
}

$client = @"
import base64, concurrent.futures, http.client, io, json, math, os, secrets, statistics, subprocess, time, wave
samples = {}
for word, data in encoded.items():
    stream = io.BytesIO()
    with wave.open(stream, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(base64.b64decode(data))
    samples[word] = stream.getvalue()
seconds = []
for data in samples.values():
    with wave.open(io.BytesIO(data)) as audio:
        seconds.append(audio.getnframes() / audio.getframerate())
print("WAV seconds min/mean/max", min(seconds), statistics.mean(seconds), max(seconds))
token = secrets.token_hex(32)

def recognize(word):
    start = time.perf_counter()
    conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=30)
    try:
        conn.request("POST", "/v1/recognize", samples[word], {
            "Authorization": "Bearer " + token, "X-Expected-Word": word, "Content-Type": "audio/wav"})
        response = conn.getresponse()
        body = response.read()
        elapsed = time.perf_counter() - start
        if response.status != 200:
            raise RuntimeError((response.status, body))
        return elapsed, json.loads(body)
    finally:
        conn.close()

with subprocess.Popen(["uvicorn", "app:app", "--no-access-log"],
                      env=dict(os.environ, VOSK_SERVICE_TOKEN=token)) as server:
    try:
        for _ in range(300):
            if server.poll() is not None:
                raise RuntimeError("server exited")
            try:
                conn = http.client.HTTPConnection("127.0.0.1", 8000, timeout=2)
                conn.request("GET", "/healthz")
                if json.loads(conn.getresponse().read())["ok"]:
                    break
            except ConnectionRefusedError:
                time.sleep(.1)
            finally:
                conn.close()
        else:
            raise TimeoutError("model unavailable")
        print("Warmup", recognize("apple"))
        for clients in (1, 4, 8):
            with concurrent.futures.ThreadPoolExecutor(clients) as pool:
                start = time.perf_counter()
                results = list(pool.map(recognize, samples))
                total = time.perf_counter() - start
            durations = sorted(t for t, _ in results)
            exact = passed = 0
            for word, (_, result) in zip(samples, results):
                heard = [i["word"] for i in result["words"]]
                target = word.split()
                exact += heard == target
                accepted = not result["missing_from_model"] and any(
                    heard[k:k+len(target)] == target and
                    min(i["conf"] for i in result["words"][k:k+len(target)]) >= .6
                    for k in range(len(heard)-len(target)+1))
                passed += accepted
                if not accepted or heard != target:
                    print(word, result["words"], result["missing_from_model"])
            print(f"{clients=} n={len(results)} {exact=} {passed=} {total=:.3f}s "
                  f"rps={len(results)/total:.2f} median={statistics.median(durations):.3f}s "
                  f"p95={durations[math.ceil(.95*len(results))-1]:.3f}s max={max(durations):.3f}s")
    finally:
        server.terminate()
"@
$source = Join-Path $PSScriptRoot 'app.py'
("encoded = " + ($samples | ConvertTo-Json -Compress) + "`n" + $client) |
    docker run -i --rm --pull never --network none --mount "type=bind,source=$source,target=/app/app.py,readonly" stanford-pronunciation-vosk:latest python -u -
if ($LASTEXITCODE -ne 0) { throw 'Benchmark failed' }
