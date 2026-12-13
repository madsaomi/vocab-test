# Generate synthetic PCM for the isolated mixed1312 stack.
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$words = docker exec mixed1312-db-1 psql -U vocab vocab_django -Atc "select distinct content->>'word' from word_versions where content->>'level'='Beginner'"
if ($LASTEXITCODE -or !$words) { throw 'Missing demo dictionary' }
$voice = [System.Speech.Synthesis.SpeechSynthesizer]::new()
$format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000, 16, 1)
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
$samples | ConvertTo-Json -Compress | docker exec -i mixed-web sh -c 'cat > /tmp/words.json'
if ($LASTEXITCODE) { throw 'Cannot transfer synthetic speech' }
