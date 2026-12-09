const sampleRate = 16_000;

export async function pronunciationWav(recording: Blob): Promise<Blob> {
  const context = new OfflineAudioContext(1, 1, sampleRate);
  const audio = await context.decodeAudioData(await recording.arrayBuffer());
  const channels = Array.from({ length: audio.numberOfChannels }, (_, channel) => audio.getChannelData(channel));
  const sampleCount = Math.min(audio.length, sampleRate * 10);
  const dataBytes = sampleCount * 2;
  const wave = new DataView(new ArrayBuffer(44 + dataBytes));

  wave.setUint32(0, 0x52494646); // RIFF
  wave.setUint32(4, 36 + dataBytes, true);
  wave.setUint32(8, 0x57415645); // WAVE
  wave.setUint32(12, 0x666d7420); // fmt
  wave.setUint32(16, 16, true);
  wave.setUint16(20, 1, true); // PCM
  wave.setUint16(22, 1, true); // Mono
  wave.setUint32(24, sampleRate, true);
  wave.setUint32(28, sampleRate * 2, true);
  wave.setUint16(32, 2, true);
  wave.setUint16(34, 16, true);
  wave.setUint32(36, 0x64617461); // data
  wave.setUint32(40, dataBytes, true);

  for (let index = 0; index < sampleCount; index += 1) {
    const mixed = channels.reduce((sum, channel) => sum + channel[index], 0) / channels.length;
    const sample = Math.min(1, Math.max(-1, mixed));
    wave.setInt16(44 + index * 2, sample * (sample < 0 ? 32768 : 32767), true);
  }
  return new Blob([wave.buffer], { type: "audio/wav" });
}
