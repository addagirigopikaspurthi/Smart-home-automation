(function () {
    class RestSocket {
        constructor() {
            this.handlers = new Map();
            window.setTimeout(() => {
                this.dispatch('connect');
                this.fetchState();
            }, 0);
        }

        on(event, callback) {
            if (!this.handlers.has(event)) {
                this.handlers.set(event, []);
            }
            this.handlers.get(event).push(callback);
            return this;
        }

        emit(event, payload) {
            if (event === 'room_changed' || event === 'room_change') {
                this.dispatch('room_changed', payload);
                return;
            }

            fetch('/api/socket', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json'
                },
                body: JSON.stringify({ event, payload })
            })
                .then((response) => response.json())
                .then((data) => this.applyServerPayload(data))
                .catch((error) => {
                    console.warn('REST socket fallback failed:', error);
                    this.dispatch('connect_error', error);
                });
        }

        fetchState() {
            fetch('/api/state')
                .then((response) => response.json())
                .then((data) => this.applyServerPayload(data))
                .catch((error) => console.warn('Unable to fetch smart home state:', error));
        }

        applyServerPayload(payload) {
            if (!payload) return;

            if (payload.device_states) {
                this.dispatch('device_states', payload.device_states);
            }

            if (Array.isArray(payload.activity_log)) {
                payload.activity_log.forEach((activity) => {
                    this.dispatch('activity_log', activity);
                });
            }

            if (Array.isArray(payload.events)) {
                payload.events.forEach((item) => {
                    this.dispatch(item.event, item.data);
                });
            }
        }

        dispatch(event, data) {
            const callbacks = this.handlers.get(event) || [];
            callbacks.forEach((callback) => callback(data));
        }
    }

    window.createSmartHomeSocket = function createSmartHomeSocket() {
        if (window.SMART_HOME_TRANSPORT !== 'rest' && typeof window.io === 'function') {
            return window.io();
        }

        return new RestSocket();
    };
}());