export const byId = id => document.getElementById(id);
export const labels = {A: 'А', B: 'Б'};

export async function api(path, payload, method = 'POST') {
  const options = payload === undefined ? {} : {
    method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)
  };
  const response = await fetch(path, {cache: 'no-store', ...options});
  const data = await response.json();
  if (!response.ok) {
    const error = new Error(typeof data.detail === 'string' ? data.detail : 'Перевірте введені значення.');
    error.status = response.status;
    throw error;
  }
  return data;
}
