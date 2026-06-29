from flask import Flask, render_template, request, jsonify
import threading
import os

try:
    from flask_socketio import SocketIO, emit
except ImportError:
    SocketIO = None

    def emit(*_args, **_kwargs):
        return None


IS_VERCEL = os.environ.get('VERCEL') == '1'


class NoopSocketIO:
    def on(self, *_args, **_kwargs):
        def decorator(func):
            return func

        return decorator

    def run(self, flask_app, **kwargs):
        flask_app.run(**kwargs)


app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'dev-secret-key')
app.config['UPLOAD_FOLDER'] = os.environ.get(
    'UPLOAD_FOLDER',
    '/tmp/uploads' if IS_VERCEL else 'uploads',
)

socketio = (
    SocketIO(app, cors_allowed_origins='*')
    if SocketIO is not None and not IS_VERCEL
    else NoopSocketIO()
)

try:
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
except OSError:
    # Serverless filesystems can be read-only outside /tmp. Uploads are optional.
    pass

# Import the voice assistant module after app setup so both local and Vercel
# deployments use the same in-memory device state helpers.
from voice_assistant import (  # noqa: E402
    device_states,
    broadcast,
    process_command,
    listen_command,
    speak,
    activity_log,
    log_activity,
)


def _transport_mode():
    return 'rest' if IS_VERCEL else 'socketio'


def _format_room(room):
    return (room or 'unknown room').replace('-', ' ').title()


def _format_device(device):
    return (device or 'device').replace('-', ' ').title()


def _coerce_bool(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {'1', 'true', 'on', 'yes'}
    return bool(value)


def _state_key(room, device):
    if not room or not device:
        return None

    direct_key = f'{room}-{device}'
    if direct_key in device_states:
        return direct_key

    aliases = {
        'main-light': 'lights',
        'floor-lamp': 'lights',
        'counter-light': 'lights',
        'ceiling-light': 'lights',
        'bedside-lamp': 'lights',
        'ceiling-fan': 'fan',
        'exhaust-fan': 'fan',
        'air-conditioner': 'ac',
        'thermostat': 'ac',
    }
    aliased_key = f'{room}-{aliases.get(device, device)}'
    return aliased_key if aliased_key in device_states else direct_key


def _apply_device_control(data):
    room = data.get('room') or data.get('room_id') or 'living-room'
    device = data.get('device_id') or data.get('device') or data.get('action') or 'device'
    state = _coerce_bool(data.get('state', data.get('value', False)))
    device_type = data.get('type', 'toggle')
    key = _state_key(room, device)

    if key:
        device_states.setdefault(key, {'value': False, 'type': device_type})
        device_states[key]['value'] = state
        device_states[key]['type'] = device_type

    activity = log_activity(
        f'{_format_room(room)} {_format_device(device)} turned {'ON' if state else 'OFF'}',
        'manual',
    )

    return {
        'device': device,
        'device_id': device,
        'room': room,
        'value': state,
        'state': state,
        'type': device_type,
        'activity': activity,
    }


def _apply_temperature_control(data):
    room = data.get('room') or data.get('room_id') or 'living-room'
    device = data.get('device_id') or data.get('device') or 'ac'
    raw_temperature = data.get('temperature', data.get('value', 24))
    temperature = int(raw_temperature)
    key = _state_key(room, device)

    if key:
        device_states.setdefault(key, {'value': True, 'type': 'temperature'})
        device_states[key]['value'] = True
        device_states[key]['type'] = 'temperature'
        device_states[key]['temperature'] = temperature

    activity = log_activity(
        f'{_format_room(room)} {_format_device(device)} temperature set to {temperature} C',
        'manual',
    )

    return {
        'device': device,
        'device_id': device,
        'room': room,
        'temperature': temperature,
        'value': temperature,
        'state': True,
        'type': 'temperature',
        'activity': activity,
    }


def _json_events(events):
    return jsonify({
        'events': events,
        'device_states': device_states,
        'activity_log': activity_log[-10:],
    })


def _event(name, data):
    return {'event': name, 'data': data}


@app.route('/')
def index():
    return render_template('index.html', transport=_transport_mode())


@app.route('/api/state')
def api_state():
    return jsonify({
        'device_states': device_states,
        'activity_log': activity_log[-10:],
    })


@app.route('/api/socket', methods=['POST'])
def api_socket():
    data = request.get_json(silent=True) or {}
    event_name = data.get('event')
    payload = data.get('payload') or {}
    events = []

    if event_name in {'device_control', 'device_update'}:
        update = _apply_device_control(payload)
        events.extend([
            _event('device_update', update),
            _event('device_state_changed', update),
            _event('activity_log', update['activity']),
        ])
    elif event_name == 'temperature_control':
        update = _apply_temperature_control(payload)
        events.extend([
            _event('temperature_update', update),
            _event('temperature_changed', update),
            _event('device_update', update),
            _event('activity_log', update['activity']),
        ])
    elif event_name == 'voice_command':
        command = payload.get('command', '')
        response = process_command(command)
        events.extend([
            _event('voice_response', {'response': response}),
            _event('device_states', device_states),
        ])
    elif event_name in {'room_changed', 'room_change'}:
        events.append(_event('room_changed', {'room': payload.get('room')}))
    else:
        events.append(_event('error', {'message': f'Unsupported event: {event_name}'}))

    return _json_events(events)


@app.route('/process_audio', methods=['POST'])
def process_audio():
    command = 'turn on lights'
    return jsonify({'command': command})


@socketio.on('connect')
def handle_connect():
    print('Client connected')
    emit('device_states', device_states)
    for activity in activity_log[-10:]:
        emit('activity_log', activity)


@socketio.on('disconnect')
def handle_disconnect():
    print('Client disconnected')


@socketio.on('device_update')
def handle_device_update(data):
    update = _apply_device_control(data or {})
    emit('device_update', update, broadcast=True)
    emit('activity_log', update['activity'], broadcast=True)


@socketio.on('device_control')
def handle_device_control(data):
    update = _apply_device_control(data or {})
    emit('device_update', update, broadcast=True)
    emit('device_state_changed', update, broadcast=True)
    emit('activity_log', update['activity'], broadcast=True)


@socketio.on('temperature_control')
def handle_temperature_control(data):
    update = _apply_temperature_control(data or {})
    emit('temperature_update', update, broadcast=True)
    emit('temperature_changed', update, broadcast=True)
    emit('device_update', update, broadcast=True)
    emit('activity_log', update['activity'], broadcast=True)


@socketio.on('room_changed')
@socketio.on('room_change')
def handle_room_changed(data):
    emit('room_changed', data or {}, broadcast=True)


@socketio.on('voice_command')
def handle_voice_command(data):
    command = (data or {}).get('command', '').lower()
    response = process_command(command)
    emit('voice_response', {'response': response}, broadcast=True)
    emit('device_states', device_states, broadcast=True)


def run_voice_assistant():
    print('Home automation system ready')
    pass


if __name__ == '__main__':
    voice_thread = threading.Thread(target=run_voice_assistant, daemon=True)
    voice_thread.start()

    port = int(os.environ.get('PORT', '8080'))
    try:
        socketio.run(app, debug=True, host='127.0.0.1', port=port)
    except OSError as exc:
        if exc.errno in {98, 10048}:
            print(f'Port {port} is already in use. Trying port {port + 1}...')
            socketio.run(app, host='127.0.0.1', port=port + 1, debug=True)
        else:
            raise