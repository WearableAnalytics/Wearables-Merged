import type { Response } from 'express';
import { Kafka, logLevel as KafkaLogLevel, type Consumer } from 'kafkajs';
import { randomBytes } from 'node:crypto';
import config from '../config.js';
import { logger } from '../logger.js';

const DEBOUNCE_MS = 1500;
const LP_PATIENT_REGEX =
  /(?:^|,)(?:patient-id|patient_id|device-id)=(?:Patient\/)?([^,\s]+)|(?:^|,)device-id-reference=Patient\/([^,\s]+)/;

function extractPatientIdFromMessage(raw: string): string | null {
  const lpMatch = LP_PATIENT_REGEX.exec(raw);
  if (lpMatch) {
    return lpMatch[1] ?? lpMatch[2] ?? null;
  }
  if (raw.startsWith('{')) {
    try {
      const obj = JSON.parse(raw) as Record<string, unknown>;
      const id =
        obj.patientId ??
        obj.patient_id ??
        obj['patient-id'] ??
        obj.deviceId ??
        obj.device_id;
      if (typeof id === 'string' && id.trim()) {
        return id.replace(/^Patient\//, '').trim();
      }
    } catch {
      // ignore non-JSON
    }
  }
  return null;
}

class LiveTelemetryBus {
  private clientsByPatient = new Map<string, Set<Response>>();
  private debounceTimers = new Map<string, ReturnType<typeof setTimeout>>();
  private pendingLatestTs = new Map<string, string>();
  private consumer: Consumer | null = null;
  private consumerStarting: Promise<void> | null = null;

  private get totalClients(): number {
    let count = 0;
    for (const set of this.clientsByPatient.values()) count += set.size;
    return count;
  }

  subscribe(patientId: string, res: Response): () => void {
    let set = this.clientsByPatient.get(patientId);
    if (!set) {
      set = new Set();
      this.clientsByPatient.set(patientId, set);
    }
    set.add(res);

    if (config.kafka.brokers.length > 0 && !this.consumer && !this.consumerStarting) {
      void this.startConsumer();
    }

    return () => {
      const currentSet = this.clientsByPatient.get(patientId);
      if (currentSet) {
        currentSet.delete(res);
        if (currentSet.size === 0) {
          this.clientsByPatient.delete(patientId);
          const timer = this.debounceTimers.get(patientId);
          if (timer) {
            clearTimeout(timer);
            this.debounceTimers.delete(patientId);
          }
          this.pendingLatestTs.delete(patientId);
        }
      }
      if (this.totalClients === 0) {
        void this.stopConsumer();
      }
    };
  }

  notifyPatient(patientId: string, latestTimestamp?: string, immediate = false): void {
    const clients = this.clientsByPatient.get(patientId);
    if (!clients || clients.size === 0) return;

    const ts = latestTimestamp || new Date().toISOString();
    this.pendingLatestTs.set(patientId, ts);

    if (immediate) {
      this.flushPatient(patientId);
      return;
    }

    // Debounce bursts and give  ~1.5s to commit the write
    if (!this.debounceTimers.has(patientId)) {
      const timer = setTimeout(() => {
        this.debounceTimers.delete(patientId);
        this.flushPatient(patientId);
      }, DEBOUNCE_MS);
      this.debounceTimers.set(patientId, timer);
    }
  }

  private flushPatient(patientId: string): void {
    const clients = this.clientsByPatient.get(patientId);
    if (!clients || clients.size === 0) return;
    const latestTimestamp = this.pendingLatestTs.get(patientId) ?? new Date().toISOString();
    this.pendingLatestTs.delete(patientId);

    const payload = `event: telemetry\ndata: ${JSON.stringify({ patientId, latestTimestamp })}\n\n`;
    for (const client of clients) {
      if (!client.writableEnded) {
        client.write(payload);
      }
    }
  }

  private async startConsumer(): Promise<void> {
    if (this.consumer || this.consumerStarting || config.kafka.brokers.length === 0) {
      return;
    }

    const startPromise = (async () => {
      try {
        const kafka = new Kafka({
          clientId: 'wearables-bff-live',
          brokers: config.kafka.brokers,
          logLevel: KafkaLogLevel.WARN,
        });
        const groupId = `wearables-bff-live-${randomBytes(4).toString('hex')}`;
        const consumer = kafka.consumer({ groupId });
        await consumer.connect();
        await consumer.subscribe({ topic: config.kafka.liveTopic, fromBeginning: false });
        await consumer.run({
          eachMessage: async ({ message }) => {
            if (this.clientsByPatient.size === 0 || !message.value) return;
            const raw = message.value.toString('utf8');
            const patientId = extractPatientIdFromMessage(raw);
            if (!patientId || !this.clientsByPatient.has(patientId)) return;
            this.notifyPatient(patientId, new Date().toISOString(), false);
          },
        });
        this.consumer = consumer;
        logger.info('Live telemetry Kafka consumer started', {
          topic: config.kafka.liveTopic,
          brokers: config.kafka.brokers,
        });

        // If all clients disconnected while connecting, shut down
        if (this.totalClients === 0) {
          await this.stopConsumer();
        }
      } catch (err) {
        logger.error('Failed to start live telemetry Kafka consumer', err as Error);
      } finally {
        this.consumerStarting = null;
      }
    })();

    this.consumerStarting = startPromise;
    await startPromise;
  }

  private async stopConsumer(): Promise<void> {
    if (this.consumerStarting) {
      await this.consumerStarting;
    }
    const active = this.consumer;
    if (!active) return;
    this.consumer = null;
    try {
      await active.disconnect();
      logger.info('Live telemetry Kafka consumer stopped (no active subscribers)');
    } catch (err) {
      logger.warn('Error disconnecting live telemetry Kafka consumer', {
        error: err instanceof Error ? err.message : String(err),
      });
    }
  }
}

export const liveTelemetryBus = new LiveTelemetryBus();
